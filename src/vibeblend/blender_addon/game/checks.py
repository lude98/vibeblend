"""Checks without render (spec 16): registered functions with a stable finding id '<check>:<where>'.

vb.qa(target) runs every check whose input step has published outputs (a step that never ran or lost its outputs
makes its checks wait), and reports changes against the previous run; vb.qa_waive(id, reason) marks intended
deviations. Corrections as parameter changes and the convergence loop arrive in stage 3."""
import math
import os
import re
from collections import namedtuple

import numpy as np

from . import facets, gltfcheck, ids, ledger, profile, status, step
from .step import Action, Finding

Check = namedtuple("Check", "name area needs fn")
REGISTRY = {}
WAIT = ("todo", "missing")
UPSTREAM = {"bake_compare": "bake"}  # checks of a step that waits on another one wait for that one
OPTIONAL = ("texture", "rig", "skin", "animation")  # steps that apply to some assets only: elsewhere their checks neither run nor wait
SEV = ("error", "warn", "info")
ROUND_DEG = 30.0   # edges bending less than this belong to a rounding (shading checks)
NEEDLE = 1e-6      # face area / longest edge^2 below this: a face without area (calibrated, docs/kalibrierung.md)
MAX_LINES = 12


APPLIES = {}  # check name -> predicate(asset): checks for an opt-in feature neither run nor wait elsewhere


def check(name, area, needs, applies=None):
    def deco(fn):
        REGISTRY[name] = Check(name, area, needs, fn)
        if applies:
            APPLIES[name] = applies
        return fn
    return deco


def F(name, severity, where, text, fix=None, action=None):
    return Finding(f"{name}:{where}", severity, where, text, fix, action)


class QaCtx:
    def __init__(self, a):
        self.a, self.cfg = a, a.config
        L = ledger.current()

        def data(s):
            return (L.step(a.uid, s) or {}).get("data") or {}
        self.plan = data("plan")
        self.uv = data("unwrap").get("uv", {})
        self.pivots = data("pivot").get("pivots", {})
        self.lows = data("lowpoly").get("lows", {})
        self.compare = data("bake_compare")
        self.bake = {o["vb_part"]: o for o in a.generated() if o.get("vb_part") and o.name.endswith("_bake")}
        self.bake_recs = {k: r for k, r in L.asset(a.uid).get("steps", {}).items()
                          if k.startswith("bake/") and r.get("state") == "done"}  # units and composes (bakechecks)
        try:
            self.ppm = profile.px_per_m(profile.camera(self.cfg))
        except ValueError:
            self.ppm = None
        try:
            self.texel = profile.texel_target(self.cfg)
        except ValueError:
            self.texel = None
        self._arrays = {}

    def workflow(self, part_uid):
        return self.plan.get("parts", {}).get(part_uid, {}).get("workflow")

    def bakes(self):
        return sorted(self.bake.items(), key=lambda kv: kv[1].name)

    def arrays(self, o):
        if o.name not in self._arrays:
            self._arrays[o.name] = MeshArrays(o.data)
        return self._arrays[o.name]


class MeshArrays:
    """numpy views of a mesh: co, loops (vertex, edge, polygon), polygon normals/areas, corner normals."""

    def __init__(self, me):
        nv, ne, nl, npl = len(me.vertices), len(me.edges), len(me.loops), len(me.polygons)
        self.nv, self.ne, self.np = nv, ne, npl
        self.co = _get(me.vertices, "co", nv, 3, np.float64)
        self.ev = _get(me.edges, "vertices", ne, 2, np.int64)
        self.lv = _get(me.loops, "vertex_index", nl, 1, np.int64)
        self.le = _get(me.loops, "edge_index", nl, 1, np.int64)
        self.ls = _get(me.polygons, "loop_start", npl, 1, np.int64)
        self.lt = _get(me.polygons, "loop_total", npl, 1, np.int64)
        self.lp = np.repeat(np.arange(npl), self.lt)
        self.pn = _get(me.polygons, "normal", npl, 3, np.float64)
        self.pa = _get(me.polygons, "area", npl, 1, np.float64)
        if hasattr(me, "corner_normals"):
            self.cn = _get(me.corner_normals, "vector", nl, 3, np.float64)
        else:  # Blender < 4.1
            me.calc_normals_split()
            self.cn = _get(me.loops, "normal", nl, 3, np.float64)

    def nxt(self, i):
        p = self.lp[i]
        j = i + 1
        return np.where(j < self.ls[p] + self.lt[p], j, self.ls[p])

    def edge_faces(self):
        """Edges with exactly two faces: (edge, loop in face 1, loop in face 2) and the face count per edge."""
        counts = np.bincount(self.le, minlength=self.ne)
        order = np.argsort(self.le, kind="stable")
        starts = np.concatenate(([0], np.cumsum(counts)[:-1]))
        e2 = np.nonzero(counts == 2)[0]
        return e2, order[starts[e2]], order[starts[e2] + 1], counts

    def manifold_info(self):
        """Per two-face edge: dihedral angle (deg), whether the corner normals are split, both faces, the edge."""
        e2, i1, i2, _c = self.edge_faces()
        f1, f2 = self.lp[i1], self.lp[i2]
        dih = angle(self.pn[f1], self.pn[f2])
        split = (angle(self.cn[i1], self.cn[self.nxt(i2)]) > 1.0) | (angle(self.cn[self.nxt(i1)], self.cn[i2]) > 1.0)
        return e2, f1, f2, dih, split


def _get(coll, prop, n, comps, dtype):
    a = np.empty(n * comps, dtype=dtype)
    if n:
        coll.foreach_get(prop, a)
    return a.reshape(-1, comps) if comps > 1 else a


def angle(a, b):
    return np.degrees(np.arccos(np.clip((a * b).sum(-1), -1.0, 1.0)))


def regions(n, a, b):
    """Connected components of n items joined by the pairs (a[i], b[i]): smallest member index per item."""
    lab = np.arange(n)
    while True:
        m = np.minimum(lab[a], lab[b])
        new = lab.copy()
        np.minimum.at(new, a, m)
        np.minimum.at(new, b, m)
        new = new[new]
        if np.array_equal(new, lab):
            return lab
        lab = new


def world_box(objs):
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for o in objs:
        if o is None or o.type != "MESH" or not len(o.data.vertices):
            continue
        co = _get(o.data.vertices, "co", len(o.data.vertices), 3, np.float64)
        w = np.c_[co, np.ones(len(co))] @ np.array(o.matrix_world).T
        lo, hi = np.minimum(lo, w[:, :3].min(axis=0)), np.maximum(hi, w[:, :3].max(axis=0))
    return lo, hi


def _fmt(n):
    from .steps import fmt_count
    return fmt_count(n)


# --- geometry checks ---------------------------------------------------------------------------------------------
@check("topo.nonmanifold", "geometry", "freeze")
def _nonmanifold(ctx):
    for _u, o in ctx.bakes():
        n = int((np.bincount(ctx.arrays(o).le, minlength=ctx.arrays(o).ne) > 2).sum())
        if n:
            yield F("topo.nonmanifold", "warn", o.name, f"{n} edges with more than 2 faces", "fix the source topology")


@check("topo.degenerate", "geometry", "freeze")
def _degenerate(ctx):
    for u, o in ctx.bakes():
        A = ctx.arrays(o)
        if not A.np:
            continue
        # shape, not size: a 0.2 mm triangle is fine, a sliver with three collinear corners is not
        edge = np.linalg.norm(A.co[A.lv] - A.co[A.lv[A.nxt(np.arange(len(A.lv)))]], axis=1)
        longest = np.zeros(A.np)
        np.maximum.at(longest, A.lp, edge)
        n = int((A.pa <= NEEDLE * longest ** 2).sum())
        if n:
            # with a chamfer of hardsurface, usually chamfers wider than a face next to their edge, folded flat
            bv = _bevel_segments(ids.find(u)) is not None
            yield F("topo.degenerate", "warn", o.name, f"{n} faces without area",
                    "a narrower VB_Bevel width on the part (a hand edit is kept), or round that end in the source"
                    if bv else "merge by distance in the source")


@check("topo.loose", "geometry", "freeze")
def _loose(ctx):
    for _u, o in ctx.bakes():
        A = ctx.arrays(o)
        used = np.zeros(A.nv, dtype=bool)
        used[A.lv] = True
        nv = int((~used).sum())
        ne = int((np.bincount(A.le, minlength=A.ne) == 0).sum())
        if nv or ne:
            txt = ", ".join(t for t in (f"{nv} loose vertices" if nv else "", f"{ne} loose edges" if ne else "") if t)
            yield F("topo.loose", "warn", o.name, txt, "delete loose geometry in the source")


@check("xform.pivot", "geometry", "pivot")
def _pivot(ctx):
    for m, rec in sorted(ctx.pivots.items()):
        parts = [ids.find(u) for u in ctx.plan.get("meshes", {}).get(m, {}).get("parts", [])]
        lo, hi = world_box(parts)
        if not np.isfinite(lo).all():
            continue
        v = rec["matrix"]
        t = np.array([v[3], v[7], v[11]])
        d = float(np.linalg.norm(np.maximum(0.0, np.maximum(lo - t, t - hi))))
        if d > 0.5 * float(np.linalg.norm(hi - lo)):
            yield F("xform.pivot", "warn", m, f"pivot {d:.2g} m outside the mesh", f"pivots={{'{m}': 'base'}}",
                    Action("asset", "pivots", {m: "base"}))


@check("xform.scale", "geometry", "plan")
def _zero_scale(ctx):
    """A part scaled to (almost) nothing on an axis: flat in the bake and the export, its normals undefined."""
    for p in ctx.a.parts:
        sc = p.matrix_world.to_3x3()
        cols = [sc.col[i].length for i in range(3)]
        if min(cols) < 1e-6 * max(max(cols), 1e-12) or min(cols) < 1e-9:
            axis = "xyz"[cols.index(min(cols))]
            yield F("xform.scale", "error", p.name, f"scale {min(cols):.2g} on {axis}: the part is flat",
                    f"bpy.data.objects[{p.name!r}].scale = (1.0, 1.0, 1.0)")


@check("xform.socket", "geometry", "plan")
def _socket_scale(ctx):
    """Sockets carry location and rotation into the engine; a scale or mirror there scales what gets attached."""
    for o in ctx.a.objects:
        if o.type != "EMPTY" or not o.name.startswith("SOCKET_"):
            continue
        _loc, _rot, sc = o.matrix_world.decompose()
        flip = o.matrix_world.to_3x3().determinant() < 0
        if flip or max(abs(abs(c) - 1.0) for c in sc) > 1e-3:
            what = "mirrored" if flip else "scale " + ", ".join(f"{abs(c):.3g}" for c in sc)
            yield F("xform.socket", "warn", o.name, f"{what}: attached actors get it in the engine",
                    f"from mathutils import Matrix; o = bpy.data.objects[{o.name!r}]; "
                    f"loc, rot, _s = o.matrix_world.decompose(); "
                    f"o.matrix_world = Matrix.LocRotScale(loc, rot, None)")


STRIP = 0.1   # shade.flat: a flat region counts from area >= STRIP x its extent squared (a square: 0.5)


@check("shade.flat", "shading", "freeze")
def _flat(ctx):
    for u, o in ctx.bakes():
        if ctx.workflow(u) != "midpoly":
            continue
        A = ctx.arrays(o)
        if not A.np:
            continue
        dev = np.zeros(A.np, dtype=bool)
        np.logical_or.at(dev, A.lp, angle(A.cn, A.pn[A.lp]) > 8.0)
        _e, f1, f2, dih, _s = A.manifold_info()
        flat = dih < 1.0
        lab = regions(A.np, f1[flat], f2[flat])
        area = np.bincount(lab, weights=A.pa, minlength=A.np)
        # a strip (under 1:10) is a facet of a curved surface, a tube's side: it shades smooth by design
        lo, hi = np.full((A.np, 3), np.inf), np.full((A.np, 3), -np.inf)
        np.minimum.at(lo, lab[A.lp], A.co[A.lv])
        np.maximum.at(hi, lab[A.lp], A.co[A.lv])
        wide = area >= STRIP * np.square(np.linalg.norm(hi - lo, axis=1))
        big = (area[lab] >= 0.05 * A.pa.sum()) & wide[lab]
        tot = A.pa[big].sum()
        share = float(A.pa[big & dev].sum() / tot) if tot else 0.0
        if share > 0.2:
            yield F("shade.flat", "warn", o.name, f"shading gradients on {share:.0%} of the flat area",
                    "weighted normals (workflow='midpoly')")


@check("shade.faceted", "shading", "freeze")
def _faceted(ctx):
    hs = step.REGISTRY.get("hardsurface")
    angle_now = step.resolve_params(hs(), ctx.a)[0].get("angle") if hs else None
    act = Action("hardsurface", "angle", ROUND_DEG) if angle_now is not None and angle_now != ROUND_DEG else None
    for u, o in ctx.bakes():
        if ctx.workflow(u) == "highlow":  # the normal map baked from the high carries the rounding (uv.hard_seam
            continue                       # reports hard edges the bake cannot carry)
        A = ctx.arrays(o)
        _e, _f1, _f2, dih, split = A.manifold_info()
        n = int(((dih > 1.0) & (dih <= ROUND_DEG) & split).sum())
        if n >= 4:
            yield F("shade.faceted", "warn", o.name, f"{n} faceted edges on roundings", "hardsurface angle=30", act)


@check("sil.facets", "geometry", "freeze")
def _silhouette(ctx):
    if ctx.ppm is None:
        return
    sil = profile.silhouette_px(ctx.cfg)
    for u, o in ctx.bakes():
        A = ctx.arrays(o)
        e2, f1, f2, dih, split = A.manifold_info()
        cand = (dih > 1.0) & (dih < 60.0) & ~split
        if not cand.any():
            continue
        ev = A.ev[e2[cand]]
        length = np.linalg.norm(A.co[ev[:, 0]] - A.co[ev[:, 1]], axis=1)
        c = 2.0 * np.minimum(A.pa[f1[cand]], A.pa[f2[cand]]) / np.maximum(length, 1e-12)
        err = float(((c / 2.0) * np.tan(np.radians(dih[cand]) / 4.0)).max() * ctx.ppm)
        if err > sil:
            low = ctx.lows.get(u) or {}
            if low.get("source") == "reduced":  # a low decimated from the high: a tighter error keeps more of it
                mp = round(float(low.get("max_px") or sil) * sil / err, 3)
                yield F("sil.facets", "warn", o.name, f"round edges show {err:.2g} px facets (max {sil:g})",
                        f"lowpoly max_px={mp:g}", Action("lowpoly", "max_px", mp))
                continue
            k = math.ceil(math.sqrt(err / sil))
            segs = _bevel_segments(ids.find(u))
            yield F("sil.facets", "warn", o.name, f"round edges show {err:.2g} px facets (max {sil:g})",
                    f"about {k}x segments", Action("hardsurface", "segments", segs * k) if segs else None)


def _bevel_segments(part):
    """Segments of the part's VibeBlend bevel (midpoly), else None (no bevel: segments change nothing)."""
    for m in getattr(part, "modifiers", ()):
        if m.type == "BEVEL" and "VB_Bevel" in m.name:
            return int(m.segments)
    return None


@check("sil.tiny", "geometry", "hardsurface")
def _tiny(ctx):
    if ctx.ppm is None:
        return
    for p in ctx.a.parts:
        bv = p.modifiers.get("VB_Bevel")
        if bv is not None and bv.type == "BEVEL" and bv.width * ctx.ppm < 1.0:
            yield F("sil.tiny", "info", p.name, f"bevel {bv.width * 1000:.2g}mm is under 1 px at the design distance",
                    "a larger width, or workflow='bevelbake'")


@check("budget.tris", "budget", "freeze")
def _budget(ctx):
    total = sum(len(o.data.polygons) for _u, o in ctx.bakes())
    budget = profile.tri_budget(ctx.cfg)
    if total > budget:
        yield F("budget.tris", "warn", ctx.a.name, f"{_fmt(total)} tris > {_fmt(budget)} recommended "
                f"({ctx.cfg.get('platform')} {ctx.cfg.get('importance')})", "fewer segments, or importance=")


LOD_TRIS = 2000  # an export mesh above this without LODs gets lod.missing (Unreal without Nanite)


@check("lod.missing", "budget", "freeze")
def _lods(ctx):
    from .steps import lod as _lod
    if ctx.cfg.get("engine", "unreal") != "unreal" or ctx.cfg.get("nanite"):
        return  # Nanite and Godot make their own levels (spec 9)
    try:
        if _lod.levels_for(_lod.requested(ctx.a)) > 0:
            return
    except Exception:
        return
    for m, rec in sorted(ctx.plan.get("meshes", {}).items()):
        if rec.get("lods"):
            continue
        tris = sum(len(ctx.bake[u].data.polygons) for u in rec["parts"] if u in ctx.bake)
        if tris > LOD_TRIS:
            yield F("lod.missing", "warn", m, f"{_fmt(tris)} tris without LODs: vb.lod('#{ctx.a.name}')")


@check("name.parts", "naming", "plan")
def _names(ctx):
    for p in ctx.a.parts:
        if re.search(r"\.\d{3}$", p.name) or re.search(r"\s", p.name) or not p.name.isascii():
            yield F("name.parts", "warn", p.name, "rename: engines keep '.001', spaces and non-ASCII")


@check("coll.missing", "collision", "plan")
def _collision(ctx):
    from .steps import collision as _coll
    for m, rec in sorted(ctx.plan.get("meshes", {}).items()):
        if not rec.get("collision") and not _coll.bodies(ctx.a, m):
            yield F("coll.missing", "warn", m, f"no collision: vb.collision('#{ctx.a.name}') or add UCX_{m}_00")


@check("size.plausible", "geometry", "plan")
def _size(ctx):
    lo, hi = world_box(ctx.a.parts)
    if not np.isfinite(lo).all():
        return
    dim = float((hi - lo).max())
    if dim < 0.02 or dim > 50.0:
        yield F("size.plausible", "warn", ctx.a.name, f"{dim:.3g} m: check units and scale")


@check("name.engine", "naming", "plan")
def _engine_names(ctx):
    """Names that become file names and engine names: asset, texture sets, sockets (letters, digits, _ and - only);
    export meshes keep plan's name_chars for characters and get an info for a missing SM_ (SK_ when jointed) prefix."""
    names = [ctx.a.name] + sorted(ctx.cfg.get("texsets") or {}) + sorted(
        o.name for o in ctx.a.objects if o.name.startswith("SOCKET_"))
    for n in names:
        clean = re.sub(r"[^0-9A-Za-z_-]", "_", n)
        if clean != n:
            yield F("name.engine", "warn", n, f"{n}: letters, digits, _ and - only (engines and file names make it {clean})",
                    f"rename to {clean}")
    for m in sorted(ctx.plan.get("meshes", {})):
        pre = ctx.a.prefix
        if not m.startswith(pre):
            yield F("name.engine", "info", m, f"{m}: no {pre} prefix (convention {pre}<Asset>_<Name>)",
                    f"merge={{'{pre}{m}': [...]}}")


@check("units.scene", "geometry", "plan")
def _units(ctx):
    s = ctx.a.scene.unit_settings.scale_length
    if abs(s - 1) > 1e-6:
        yield F("units.scene", "warn", ctx.a.scene.name,
                f"unit scale {s:g}: VibeBlend reads Blender units as metres (size, texel density) and the FBX export "
                f"scales by it",
                f"bpy.context.scene.unit_settings.scale_length = 1.0, then scale the parts by {s:g} and apply")


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


@check("gltf.valid", "file", "plan")
def _gltf_valid(ctx):
    """Khronos glTF Validator on each GLB the Godot export published (silent when no validator is installed)."""
    rec = ledger.current().step(ctx.a.uid, "export/godot") or {}
    data = rec.get("data") or {}
    out, files = data.get("out"), data.get("files") or {}
    glbs = [n for n in sorted(files) if n.lower().endswith(".glb") and out and os.path.isfile(os.path.join(out, n))]
    if not glbs:
        return
    exe, problem = gltfcheck.find_validator()
    if exe is None and problem is None:
        return
    for n in glbs:
        res = {"failed": problem} if problem else gltfcheck.validate(os.path.join(out, n), exe, key=files[n])
        if "failed" in res:
            yield F("gltf.valid", "info", n, f"glTF Validator could not check it: {res['failed']}")
        elif res["errors"] or res["warnings"]:
            first = res["messages"][0] if res["messages"] else {"code": "?", "pointer": "?"}
            yield F("gltf.valid", "error" if res["errors"] else "warn", n,
                    f"glTF Validator {res['version']}: {_plural(res['errors'], 'error')}, "
                    f"{_plural(res['warnings'], 'warning')}; first {first['code']} at {first['pointer']}",
                    f"report: {res['report']}")


def _pow2_floor(n):
    return 1 << (max(int(n), 1).bit_length() - 1)


@check("budget.res", "budget", "unwrap")
def _res(ctx):
    mx = profile.max_res(ctx.cfg)
    for t, rec in sorted(ctx.uv.items()):
        if not rec.get("res"):
            continue
        w, h = (int(v) for v in rec["res"])
        if max(w, h) > mx:
            w2, h2 = _pow2_floor(w), _pow2_floor(h)
            while max(w2, h2) > mx and min(w2, h2) > 1:
                w2, h2 = max(w2 // 2, 1), max(h2 // 2, 1)
            yield F("budget.res", "warn", t, f"{w}x{h} > {mx} max for {ctx.cfg.get('platform')}",
                    f"vb.unwrap('#{ctx.a.name}', res=({w2}, {h2}))")
        elif (w & (w - 1)) or (h & (h - 1)):
            yield F("budget.res", "warn", t,
                    f"{w}x{h} is not a power of two: no mips or streaming in Unreal, worse compression",
                    f"vb.unwrap('#{ctx.a.name}', res=({_pow2_floor(w)}, {_pow2_floor(h)}))")


@check("xform.pivot_tilt", "geometry", "pivot")
def _pivot_tilt(ctx):
    from .steps.pivot import MODES
    for m, rec in sorted(ctx.pivots.items()):
        if rec.get("mode") not in MODES:
            continue  # an Empty as pivot is the user's choice
        v = rec["matrix"]
        z = np.array([v[2], v[6], v[10]], dtype=np.float64)
        n = float(np.linalg.norm(z))
        if n < 1e-12:
            continue
        deg = math.degrees(math.acos(max(-1.0, min(1.0, float(z[2]) / n))))
        if deg > 1.0:
            uids = ctx.plan.get("meshes", {}).get(m, {}).get("parts", [])
            first = ids.find(uids[0]) if uids else None
            part = first.name if first is not None else m
            yield F("xform.pivot_tilt", "warn", m,
                    f"pivot follows {part}'s rotation, {deg:.0f} deg off Z up: the mesh lands tilted in the engine",
                    f"vb.apply('{part}', 'transforms'), or pivots={{'{m}': '<upright empty>'}}")


# --- running ------------------------------------------------------------------------------------------------------
def run(a, busy=()):
    """-> (findings sorted by severity and id, {step: number of checks waiting for it}, number of checks run).
    Steps in `busy` (a render job still running) make their checks wait as well."""
    ctx = QaCtx(a)
    states, out, waiting, n = {}, [], {}, 0
    skip = {s for s in OPTIONAL if s in step.REGISTRY and not step.REGISTRY[s]().applies(a)}
    for c in REGISTRY.values():
        need = c.needs
        if need in skip or (c.name in APPLIES and not APPLIES[c.name](a)):
            continue
        for s in [UPSTREAM.get(need), need]:  # wait for the earliest step that is missing
            if s and s not in states:
                states[s] = "todo" if s in busy else status.state(a, s)
        up = UPSTREAM.get(need)
        if up and states[up] in WAIT:
            need = up
        if states[need] in WAIT:
            waiting[need] = waiting.get(need, 0) + 1
            continue
        n += 1
        out += list(c.fn(ctx) or [])
    out.sort(key=lambda f: (SEV.index(f.severity), f.id))
    return out, waiting, n


def _line(f, cost=""):
    return f"{f.id}: {f.text}" + (f" -> {f.fix}" if f.fix else "") + cost


COST_SHOW_S = 10.0  # a fix line names what the fix runs again when that took at least this long (spec 16)
PIXEL_STEPS = ("bake", "texture", "merge")  # their time grows with the texture pixels


def pixel_ratio(recs, action):
    """New / old texture pixels of a fix that sets unwrap res (uv.density: 256 -> 4096 px is 256x the bake work),
    1.0 for any other fix."""
    from . import converge
    if converge._step_name(action.step) != "unwrap" or action.param != "res" \
            or not isinstance(action.value, (list, tuple)) or len(action.value) != 2:
        return 1.0
    uv = ((recs.get("unwrap") or {}).get("data") or {}).get("uv") or {}
    old = max((int(r["res"][0]) * int(r["res"][1]) for r in uv.values() if r.get("res")), default=0)
    return int(action.value[0]) * int(action.value[1]) / old if old else 1.0


def redo_cost(a, action, L=None):
    """([step], seconds): the pipeline steps a fix through `action` runs again (its step and every later one that is
    done) and how long their last runs took (ledger times; bake units count their worker seconds). A new unwrap
    res scales the bake, texture and merge times by the pixel ratio."""
    from . import converge
    L = L or ledger.current()
    name = converge._step_name(action.step)
    if name not in step.REGISTRY:
        return [], 0.0
    start = step.REGISTRY[name].order
    recs = L.asset(a.uid).get("steps", {})
    k_px = pixel_ratio(recs, action)
    names, total = [], 0.0
    for c in converge._pipeline(a):
        if c.order < start:
            continue
        done = [r for k, r in recs.items() if k.split("/")[0] == c.name and r.get("state") == "done"]
        if done:  # a step that ran in no measurable time runs again all the same
            names.append(c.name)
            total += sum(float(r.get("time") or 0.0) for r in done) * (k_px if c.name in PIXEL_STEPS else 1.0)
    return names, total


def _cost(a, f, L):
    """' (redoes unwrap, bake, texture: ~2 min)' for a finding whose fix reruns at least COST_SHOW_S, else ''; a
    res change says by how much the pixels grow (' (redoes unwrap, bake, texture at 16x the pixels: ~8 min)')."""
    if f.action is None:
        return ""
    names, t = redo_cost(a, f.action, L)
    if t < COST_SHOW_S:
        return ""
    k = pixel_ratio(L.asset(a.uid).get("steps", {}), f.action)
    at = f" at {k:.3g}x the pixels" if k != 1.0 else ""
    when = f"~{t:.0f} s" if t < 90 else (f"~{t / 60:.0f} min" if t < 5400 else f"~{t / 3600:.1f} h")
    return f" (redoes {', '.join(names)}{at}: {when})"


def qa(a, fix=None, max_iter=3, budget_s=None, render=True):
    """One line when clean; else a head line and at most MAX_LINES lines. Follow-up runs report new/fixed/left.
    fix='safe' first runs the correction loop (converge) and appends its result to the head line. While the loop
    waits for a job only that line comes back: the checks of a half-run round are neither run nor kept as the base
    for new/fixed/left (that stays the state before the fix)."""
    if fix not in (None, "safe"):
        return f"qa {a.name}: fix must be 'safe' (or None)"
    bad = profile.validate(a.config)
    if bad:  # a typo'd profile: one line, as plan reports it
        return f"qa {a.name}: {bad[0]}"
    extra = ""
    if fix:
        from . import converge
        extra = converge.fix(a, fix, max_iter, budget_s)
        if converge.WAIT in extra:
            return f"qa {a.name}: {extra}"
    busy = set()
    if render:
        from .steps import bake_compare
        busy = bake_compare.refresh(a, budget_s)
    findings, waiting, n = run(a, busy)
    L = ledger.current()
    q = L.asset(a.uid).setdefault("qa", {})
    waived = q.setdefault("waived", {})
    active = [f for f in findings if f.id not in waived]
    nw = len(findings) - len(active)
    last = q.get("last")
    q["last"] = {f.id: {"severity": f.severity, "text": f.text, **({"fix": f.fix} if f.fix else {})} for f in active}
    q["at"] = _pipeline_digest(a, L)
    L.save()
    nwait = sum(waiting.values())
    tail = (f", {nw} waived" if nw else "")
    wait = f"; {nwait} wait for {', '.join(sorted(waiting))}" if waiting else ""
    fixed = [i for i in (last or {}) if i not in q["last"] and i not in waived]  # waived is not fixed
    if not active:
        return (f"qa {a.name}: clean ({n} checks{tail}{', fixed ' + str(len(fixed)) if fixed else ''}){wait}"
                + (f"; {extra}" if extra else ""))
    if last is None:
        counts = ", ".join(f"{sum(f.severity == s for f in active)} {s}" for s in SEV
                           if any(f.severity == s for f in active))
        head = f"qa {a.name}: {len(active)} finding{'s' if len(active) != 1 else ''} ({counts}){tail}{wait}"
        shown = active
    else:
        new = [f for f in active if f.id not in last]
        head = f"qa {a.name}: new {len(new)}, fixed {len(fixed)}, left {len(active) - len(new)}{tail}{wait}"
        shown = new
    lines = [_line(f, _cost(a, f, L)) for f in shown]
    head += f"; {extra}" if extra else ""
    if len(lines) > MAX_LINES - 1:
        lines = lines[:MAX_LINES - 2] + [f"+{len(lines) - (MAX_LINES - 2)} more (inspect qa:{a.name})"]
    return "\n".join([head] + lines)


LIST_MAX = 40


def _pipeline_digest(a, L):
    steps = L.asset(a.uid)["steps"]
    return facets.combine(*(f"{k}:{steps[k].get('output_digest', '-')}:{steps[k].get('state')}" for k in sorted(steps)))


def listing(a):
    """inspect qa:<asset>: every open finding of the last vb.qa (new and left alike), worst first, with its fix, and
    the waived ones with their reason; says when steps ran since (the list may be out of date)."""
    L = ledger.current()
    q = L.asset(a.uid).get("qa") or {}
    last = q.get("last")
    if last is None:
        return f"qa {a.name}: not run yet (vb.qa('#{a.name}'))"
    waived = q.get("waived") or {}
    items = sorted(last.items(), key=lambda kv: (SEV.index(kv[1]["severity"]) if kv[1]["severity"] in SEV else 9,
                                                 kv[0]))
    counts = ", ".join(f"{sum(r['severity'] == s for _i, r in items)} {s}" for s in SEV
                       if any(r["severity"] == s for _i, r in items))
    head = f"qa {a.name}: " + (f"{len(items)} open ({counts})" if items else "clean")
    head += f", {len(waived)} waived" if waived else ""
    if q.get("at") is not None and q["at"] != _pipeline_digest(a, L):
        head += f"; steps ran since the last vb.qa: run vb.qa('#{a.name}') for the current list"
    lines = [f"{fid}: {r['text']}" + (f" -> {r['fix']}" if r.get("fix") else "") for fid, r in items[:LIST_MAX]]
    if len(items) > LIST_MAX:
        lines.append(f"+{len(items) - LIST_MAX} more")
    lines += [f"waived {fid}: {why}" for fid, why in sorted(waived.items())[:10]]
    return "\n".join([head] + lines)


def waive(fid, reason):
    L = ledger.current()
    for uid, rec in L.data["assets"].items():
        q = rec.get("qa") or {}
        if fid in (q.get("last") or {}) or fid in (q.get("waived") or {}):
            q.setdefault("waived", {})[fid] = reason
            rec["qa"] = q
            L.save()
            return f"qa_waive {fid}: waived ({reason})"
    return f"qa_waive {fid}: no such finding (run vb.qa first)"
