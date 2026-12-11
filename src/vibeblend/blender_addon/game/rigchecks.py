"""Checks for jointed props (13.1), registered with checks: the rig (names, one root), the rigid weights and the clips.

rig.* wait for rig, skin.* for skin, anim.* for animation; for assets of another kind none of them runs (OPTIONAL).
Weights and bones are read from the scene, the clips' samples from the animation record."""
import math
import re

import bpy

from .. import compat
from . import ledger, skelcheck
from .checks import F, check
from .steps.plan import engine_key

NORM_TOL = 1e-3       # weight sum of a vertex may be off 1 by this much
RANGE_TOL_DEG = 0.5   # beyond a joint's limits, and turning about an axis the joint does not have
LOOP_TOL_DEG = 0.5    # first and last pose of a looping clip
_NAME = re.compile(r"^[0-9A-Za-z_-]+$")
_PATH = re.compile(r'^pose\.bones\["([^"]+)"\]\.(rotation_euler|rotation_quaternion)$')


def _data(ctx, name):
    return (ledger.current().step(ctx.a.uid, name) or {}).get("data") or {}


def _armature(ctx):
    rig = _data(ctx, "rig")
    return rig, bpy.data.objects.get(rig.get("armature", ""))


@check("rig.root", "rig", "rig")
def _root(ctx):
    rig, o = _armature(ctx)
    if o is None:
        return
    roots = [b.name for b in o.data.bones if b.parent is None]
    if len(roots) != 1 or roots[0] != rig["root"]:
        yield F("rig.root", "error", o.name, f"needs exactly one root bone named {rig['root']}, found "
                f"{', '.join(roots) or 'none'}", f"vb.rig('#{ctx.a.name}', force=['{o.name}'])")


@check("rig.names", "rig", "rig")
def _names(ctx):
    _rig, o = _armature(ctx)
    if o is None:
        return
    names = [b.name for b in o.data.bones]
    bad = [n for n in names if not _NAME.match(n)]
    seen, same = {}, []
    for n in names:
        seen.setdefault(engine_key(n), []).append(n)
    for k, v in sorted(seen.items()):
        if len(v) > 1:
            same.append("/".join(v))
    if bad:
        yield F("rig.names", "error", o.name, f"bone names with characters other than letters, digits, _ and -: "
                f"{', '.join(bad)}: the engines rename them")
    elif same:
        yield F("rig.names", "error", o.name, f"bone names the engines treat as one: {', '.join(same)}")


def _weights(ctx):
    rig = _data(ctx, "rig")
    o = bpy.data.objects.get(rig.get("mesh", ""))
    if o is None:
        return None, []
    names = {g.index: g.name for g in o.vertex_groups}
    rows = [[(names.get(g.group), g.weight) for g in v.groups if g.weight > 0.0] for v in o.data.vertices]
    return o, rows


@check("skin.unweighted", "skin", "skin")
def _unweighted(ctx):
    o, rows = _weights(ctx)
    n = sum(1 for r in rows if not r)
    if n:
        yield F("skin.unweighted", "error", o.name, f"{n} of {len(rows)} vertices have no weight: they stay behind "
                "when a bone moves", f"vb.skin('#{ctx.a.name}', force=['{o.name}'])")


@check("skin.normalized", "skin", "skin")
def _normalized(ctx):
    o, rows = _weights(ctx)
    n = sum(1 for r in rows if r and abs(sum(w for _g, w in r) - 1.0) > NORM_TOL)
    if n:
        yield F("skin.normalized", "error", o.name, f"{n} vertices have weights that do not add up to 1",
                f"vb.skin('#{ctx.a.name}', force=['{o.name}'])")


@check("skin.rigid", "skin", "skin")
def _rigid(ctx):
    o, rows = _weights(ctx)
    n = sum(1 for r in rows if len(r) > 1 or (r and abs(r[0][1] - 1.0) > NORM_TOL))
    if n:
        yield F("skin.rigid", "error", o.name, f"{n} vertices are not rigid (one bone at weight 1, as mode='rigid' "
                "sets them)", f"vb.skin('#{ctx.a.name}', force=['{o.name}'])")


def _angles(act, bone):
    """[(frame, (x, y, z) degrees)] of the bone's rotation at every frame one of its rotation channels has a key."""
    from mathutils import Euler, Quaternion
    chans = {}
    for fc in compat.action_fcurves(act):
        m = _PATH.match(fc.data_path)
        if m and m.group(1) == bone:
            chans.setdefault(m.group(2), {})[fc.array_index] = fc
    out = {}
    for kind, curves in chans.items():
        frames = sorted({k.co.x for fc in curves.values() for k in fc.keyframe_points})
        for f in frames:
            if kind == "rotation_euler":
                e = Euler([curves[i].evaluate(f) if i in curves else 0.0 for i in range(3)], "XYZ")
            else:
                q = Quaternion([curves[i].evaluate(f) if i in curves else (1.0 if i == 0 else 0.0) for i in range(4)])
                e = q.to_euler("XYZ")
            out[f] = tuple(math.degrees(v) for v in e)
    return sorted(out.items())


@check("anim.range", "animation", "animation")
def _range(ctx):
    rig, anim = _data(ctx, "rig"), _data(ctx, "animation")
    for clip, c in sorted((anim.get("clips") or {}).items()):
        act = bpy.data.actions.get(c["action"])
        if act is None:
            continue
        for bone, j in sorted((rig.get("joints") or {}).items()):
            ax, (lo, hi) = "xyz".index(j["axis"]), j["limits"]
            lo_seen = hi_seen = 0.0
            turn = {}
            for _f, ang in _angles(act, bone):
                lo_seen, hi_seen = min(lo_seen, ang[ax]), max(hi_seen, ang[ax])
                for i in range(3):
                    if i != ax:
                        turn[i] = max(turn.get(i, 0.0), abs(ang[i]))
            parts = []
            if lo_seen < lo - RANGE_TOL_DEG:
                parts.append(f"{bone} reaches {lo_seen:.1f} deg about {j['axis']}, limits {lo:g}..{hi:g}")
            elif hi_seen > hi + RANGE_TOL_DEG:
                parts.append(f"{bone} reaches {hi_seen:.1f} deg about {j['axis']}, limits {lo:g}..{hi:g}")
            for i, v in sorted(turn.items()):
                if v > RANGE_TOL_DEG:
                    parts.append(("also turns" if parts else f"{bone} turns") + f" {v:.1f} deg about {'xyz'[i]}"
                                 + ("" if parts else f", a hinge about {j['axis']} only"))
            if parts:
                yield F("anim.range", "warn", f"{clip}/{bone}", "; ".join(parts))


@check("anim.loop", "animation", "animation")
def _loop(ctx):
    for clip, c in sorted((_data(ctx, "animation").get("clips") or {}).items()):
        if not c["loop"]:
            continue
        keys = sorted(c["samples"], key=float)
        first, last = c["samples"][keys[0]], c["samples"][keys[-1]]
        worst = max(((skelcheck.turn_deg(first[b], last[b]), b) for b in first if b in last), default=(0.0, ""))
        if worst[0] > LOOP_TOL_DEG:
            yield F("anim.loop", "warn", clip, f"{clip} loops, but its first and last pose differ ({worst[1]} by "
                    f"{worst[0]:.1f} deg): the loop jumps")
