"""plan: resolve parts, rigid groups, export meshes, pivots, collision, sockets and texture sets before any work."""
import json
import math
import re

import bpy

from .. import facets, ids, profile, realize, step
from ..asset import _suggest
from ..step import Finding

WORKFLOWS = ("midpoly", "bevelbake", "highlow")


def _pairing(a, authored, part_rec, bad):
    """High, cage and floaters per part (uids); highs of non-highlow parts are ignored with a warning."""
    nf = 0
    for p in a.parts:
        u, n = ids.uid(p), a.part_name(p)
        r = part_rec[u]
        high, cage = authored["high"].get(u), authored["cage"].get(u)
        floaters = authored["floaters"].get(u, [])
        if r["workflow"] != "highlow":
            for o in [x for x in (high, cage) if x is not None] + floaters:
                bad.append(Finding("pair_ignored", "warn", o.name, f"{o.name} ignored: {n} is {r['workflow']}", None))
            high = cage = None
            floaters = []
        r.update({"high": ids.uid(high) if high else None,
                  "high_source": ("authored" if high else "auto") if r["workflow"] == "highlow" else None,
                  "cage": ids.uid(cage) if cage else None, "floaters": [ids.uid(o) for o in floaters]})
        nf += len(floaters)
    return nf


@step.register
class Plan(step.Step):
    name = "plan"
    version = 2
    pipeline = True
    order = 10

    def input_key(self, ctx):
        a = ctx.asset
        objs = sorted((ids.uid(o), o.name, o.type, ids.uid(o.parent) if o.parent else "-") for o in a.objects)
        cfg = profile.key_config(a.config)
        extra = ()
        if cfg.get("merge") in ("material", "collection"):  # the grouping follows slot materials / collections
            extra = (json.dumps({m: [ids.uid(p) for p in ps] for m, ps in a.meshes().items()}, sort_keys=True),)
        return facets.combine(self.name, self.version, a.name, json.dumps(cfg, sort_keys=True, default=str),
                              json.dumps(objs), *extra)

    def run(self, ctx):
        a = ctx.asset
        cfg = a.config
        bad = ctx.findings
        for e in profile.validate(cfg):
            bad.append(Finding("profile", "error", a.name, e, None))
        parts = a.parts
        by_name = {a.part_name(p): p for p in parts}
        for o in a.objects:  # a collection instance is baked and exported with the part above it (realize.py)
            if (o.type == "EMPTY" and o.instance_type == "COLLECTION" and o.instance_collection is not None
                    and realize._owner(o) not in parts):
                near = min(parts, key=lambda q: (q.matrix_world.translation - o.matrix_world.translation).length,
                           default=None)
                fix = (f"o = bpy.data.objects[{o.name!r}]; mw = o.matrix_world.copy(); "
                       f"o.parent = bpy.data.objects[{near.name!r}]; o.matrix_world = mw") if near else None
                bad.append(Finding("instance_unowned", "warn", o.name,
                                   f"{o.name} instances collection {o.instance_collection.name!r} below no part: not "
                                   f"baked or exported", fix))
        groups = cfg.get("rigid_groups") or {"all": sorted(by_name)}
        group_of = {}
        for g, members in groups.items():
            for n in members:
                if n not in by_name:
                    bad.append(Finding("unknown_part", "error", g, f"rigid group {g}: no part {n!r}", None))
                elif n in group_of:
                    bad.append(Finding("two_groups", "error", n, f"part {n} is in groups {group_of[n]} and {g}", None))
                else:
                    group_of[n] = g
        for n in by_name:
            if n not in group_of:
                bad.append(Finding("no_group", "error", n, f"part {n} is in no rigid group", None))
        merge = cfg.get("merge", "all")
        if isinstance(merge, dict):
            for m, names in merge.items():
                for n in names:
                    if n not in by_name:
                        bad.append(Finding("unknown_part", "error", m, f"merge {m}: no part {n!r}", None))
        meshes = a.meshes()
        jointed = a.kind == "jointed"
        for m, ps in ({} if jointed else meshes).items():  # a jointed mesh holds every group, one bone each
            gs = sorted({group_of[a.part_name(p)] for p in ps if a.part_name(p) in group_of})
            if len(gs) > 1:
                bad.append(Finding("conflict_mixed_groups", "error", m,
                                   f"conflict: {m} mixes groups {', '.join(gs)} (parts "
                                   f"{', '.join(a.part_name(p) for p in ps)}); merge per group instead", None))
        pivots = cfg.get("pivots") or {}
        authored = a.authored
        joints_data = _joints(a, cfg, groups, meshes, authored, bad) if jointed or cfg.get("joints") else None
        for m, levels in ({} if jointed else authored["lods"]).items():
            if m not in meshes:
                bad.append(Finding("orphan_lods", "error", m, f"{', '.join(o.name for o in levels.values())}: "
                                   f"no export mesh {m}{_suggest(m, list(meshes))}", None))
            elif sorted(levels) != list(range(1, len(levels) + 1)):
                bad.append(Finding("lod_levels", "error", m, f"authored LODs of {m} must be _LOD1.._LOD{len(levels)} "
                                   f"without gaps (found {', '.join(str(k) for k in sorted(levels))})", None))
        for kind in ("sockets",) if jointed else ("collision", "sockets"):
            for m, objs in authored[kind].items():
                if m not in meshes:
                    bad.append(Finding(f"orphan_{kind}", "error", m,
                                       f"{', '.join(o.name for o in objs)}: no export mesh {m}", None))
        mesh_rec = {}
        for m, ps in meshes.items():
            piv = pivots.get(m, "origin")
            if piv not in ("origin", "base", "center") and bpy.data.objects.get(piv) is None:
                bad.append(Finding("pivot", "error", m, f"pivot {piv!r} of {m} not found", None))
            mesh_rec[m] = {"parts": [ids.uid(p) for p in ps], "pivot": piv,
                           "collision": [] if jointed else [ids.uid(o) for o in authored["collision"].get(m, [])],
                           "sockets": [ids.uid(o) for o in authored["sockets"].get(m, [])],
                           "lods": [] if jointed else [ids.uid(o) for _k, o in sorted(authored["lods"].get(m, {}).items())],
                           "group": group_of.get(a.part_name(ps[0])) if ps else None}
        _engine_names(a, meshes, authored, cfg, bad)
        for m in sorted(set(pivots) - set(meshes)):  # merge='material'/'collection' name the meshes themselves
            bad.append(Finding("unknown_mesh", "error", m, f"pivots: no export mesh {m!r}{_suggest(m, list(meshes))}",
                               None))
        for t, ms in (cfg.get("texsets") or {}).items():
            for m in ms:
                if m not in meshes:
                    bad.append(Finding("unknown_mesh", "error", m,
                                       f"texsets {t}: no export mesh {m!r}{_suggest(m, list(meshes))}", None))
        res = cfg.get("res", "auto")  # 'auto': unwrap picks it from the area and the target density
        res = "auto" if res in (None, "auto") else list(res) if isinstance(res, (list, tuple)) else [res, res]
        texsets = cfg.get("texsets") or {"main": list(meshes)}
        tex_of = {m: t for t, ms in texsets.items() for m in ms}
        part_wf = cfg.get("part_workflows") or {}
        part_rec = {}
        mesh_by_part = {p: m for m, ps in meshes.items() for p in ps}
        for n, p in by_name.items():
            m = mesh_by_part.get(p)
            w = part_wf.get(n, cfg.get("workflow", "midpoly"))
            if w not in WORKFLOWS:
                bad.append(Finding("workflow", "error", n, f"unknown workflow {w!r}{_suggest(str(w), list(WORKFLOWS))}",
                                   None))
            part_rec[ids.uid(p)] = {"name": n, "workflow": w,
                                    "group": group_of.get(n), "mesh": m, "texset": tex_of.get(m, "main")}
        for name, text in authored["orphans"]:
            bad.append(Finding("orphan_pair", "error", name, text, None))
        nf = _pairing(a, authored, part_rec, bad)
        ctx.data.update({"parts": part_rec, "groups": {g: [ids.uid(by_name[n]) for n in ms if n in by_name]
                                                       for g, ms in groups.items()},
                         "meshes": mesh_rec, "texsets": {t: {"meshes": ms, "res": res} for t, ms in texsets.items()}})
        if jointed and joints_data is not None:  # new fields for jointed props only: static records stay as they were
            ctx.data["joints"] = joints_data[0]
            ctx.data["root_group"] = joints_data[1]
        wf = {}
        for r in part_rec.values():
            wf[r["workflow"]] = wf.get(r["workflow"], 0) + 1
        wfs = ", ".join(f"{c} {w}" for w, c in sorted(wf.items()))
        nt = len(texsets)
        try:  # spec 9: the plan shows the target density and resolution (unwrap reports what it reached)
            target = f", target {profile.texel_target(cfg, a.scene):.0f} px/m"
        except ValueError:  # a bad camera: plan's validation names it
            target = ""
        target += ", res " + ("auto" if res == "auto" else f"{res[0]}x{res[1]}")
        return (f"{len(parts)} parts ({wfs}), {len(groups)} groups, {len(meshes)} meshes, "
                f"{nt} texset{'s' if nt != 1 else ''}" + (f", {nf} floater{'s' if nf != 1 else ''}" if nf else "")
                + target)


_AXES = ("x", "y", "z")
_JOINT_KEYS = ("parent", "pivot", "axis", "limits")


def _joints(a, cfg, groups, meshes, authored, bad):
    """Rules of a jointed prop (13.1): one rigid group per bone, exactly one root, a parent tree, a pivot empty, an axis
    and limits in degrees per joint, one skeletal mesh; authored collision and LODs are not used. Findings go to
    `bad`; returns ({group: joint}, root group) or None when the asset is no jointed prop."""
    def err(fid, where, text):
        bad.append(Finding(fid, "error", where, text, None))

    raw = cfg.get("joints") or {}
    if a.kind != "jointed":
        err("joints", a.name, "joints need kind='jointed' (vb.asset(..., kind='jointed'))")
        return None
    if len(groups) < 2:
        err("joints", a.name, "jointed: needs 2 or more rigid groups (rigid_groups={'body': [...], 'lid': [...]})")
        return {}, None
    if not isinstance(raw, dict):
        err("joints", a.name, "joints must be {group: {'parent': g, 'pivot': empty, 'axis': 'x', 'limits': (lo, hi)}}")
        return None
    out = {}
    for g, spec in raw.items():
        if g not in groups:
            err("joints", g, f"joints: no rigid group {g!r}{_suggest(str(g), list(groups))}")
            continue
        if not isinstance(spec, dict):
            err("joints", g, f"joint of {g} must be {{'parent': ..., 'pivot': ..., 'axis': ..., 'limits': (lo, hi)}}")
            continue
        for k in sorted(set(spec) - set(_JOINT_KEYS)):
            err("joints", g, f"joint of {g}: unknown key {k!r}{_suggest(k, list(_JOINT_KEYS))}")
        for k in _JOINT_KEYS:
            if k not in spec:
                err("joints", g, f"joint of {g} needs {k!r}")
        j = {}
        parent = spec.get("parent")
        if "parent" in spec:
            if not isinstance(parent, str) or parent not in groups:
                err("joints", g, f"parent {parent!r} of {g} is no rigid group{_suggest(str(parent), list(groups))}")
            else:
                j["parent"] = parent
        piv = spec.get("pivot")
        if "pivot" in spec:
            o = bpy.data.objects.get(piv) if isinstance(piv, str) else None
            if piv in ("origin", "base", "center"):
                j["pivot"] = piv
            elif o is None:
                err("joints", g, f"pivot {piv!r} of {g} not found (an empty's name, or origin/base/center)")
            elif o.type != "EMPTY":
                err("joints", g, f"pivot {piv!r} of {g} must be an empty, not a {o.type.lower()}")
            else:
                j["pivot"] = piv
        axis = spec.get("axis")
        if "axis" in spec:
            if isinstance(axis, str) and axis.lower() in _AXES:
                j["axis"] = axis.lower()
            else:
                err("joints", g, f"axis of {g} must be x, y or z, not {axis!r}")
        lim = spec.get("limits")
        if "limits" in spec:
            ok = (isinstance(lim, (list, tuple)) and len(lim) == 2
                  and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in lim)
                  and lim[0] < lim[1])
            if ok:
                j["limits"] = [float(lim[0]), float(lim[1])]
            else:
                err("joints", g, f"limits of {g} must be (low, high) degrees with low < high, not {lim!r}")
        if len(j) == len(_JOINT_KEYS):
            out[g] = j
    def parent_of(g):
        p = raw[g].get("parent") if isinstance(raw.get(g), dict) else None
        return p if isinstance(p, str) else None

    for g in raw:  # parent chains must end at a group without a joint
        path, cur = [g], parent_of(g)
        while cur in raw and cur not in path:
            path.append(cur)
            cur = parent_of(cur)
        if cur in path:
            err("joints", g, "parent loop " + " -> ".join(path + [cur]))
            break
    roots = [g for g in groups if g not in raw]
    if len(roots) != 1:
        err("joints", a.name, f"jointed: exactly one group without a joint (the root), found {len(roots)}"
            + (": " + ", ".join(roots) if roots else ""))
    if len(meshes) > 1:
        bad.append(Finding("jointed_meshes", "error", a.name, f"jointed: one skeletal mesh, found {len(meshes)} "
                           f"({', '.join(meshes)}); use merge='all'", None))
    n = sum(len(v) for v in authored["collision"].values())
    if n:
        bad.append(Finding("jointed_collision", "warn", a.name, f"{n} authored collision objects are not exported for "
                           f"jointed props (Unreal builds a Physics Asset)", None))
    try:
        from . import lod
        want = lod.requested(a)
    except step.txn.TxnFailed:
        want = None
    if authored["lods"] or want not in (None, "none", 0, False):
        bad.append(Finding("jointed_lods", "warn", a.name, "LODs are not made for jointed props yet", None))
    return out, (roots[0] if len(roots) == 1 else None)


def engine_key(name):
    """A name as the engines compare it: Unreal FNames and Windows file names ignore case, and characters other than
    letters, digits, _ and - become _ (asset names, Godot node names)."""
    return re.sub(r"[^0-9A-Za-z_-]", "_", name).lower()


def _engine_names(a, meshes, authored, cfg, bad):
    """Spec 17: names stay unique after the engine cleans them (export meshes, texture sets, sockets per mesh)."""
    groups = [("export meshes", None, list(meshes)),
              ("texture sets", None, list((cfg.get("texsets") or {}).keys()))]
    for m in meshes:
        groups.append(("sockets", m, [o.name for o in authored["sockets"].get(m, [])]))
    for what, where, names in groups:
        seen = {}
        for n in names:
            k = engine_key(n)
            if k in seen:
                bad.append(Finding("name_clash", "error", where or n,
                                   f"{what}{' of ' + where if where else ''} {seen[k]} and {n}: one name in the engine "
                                   f"({k}; case and characters other than letters, digits, _ and - do not count)",
                                   None))
            else:
                seen[k] = n
    for m in meshes:
        if engine_key(m) != m.lower():
            bad.append(Finding("name_chars", "warn", m, f"{m}: becomes {re.sub(r'[^0-9A-Za-z_-]', '_', m)} in the "
                               f"engine (letters, digits, _ and - only)", None))
