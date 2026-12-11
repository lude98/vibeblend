"""pivot: the pivot of every export mesh, from config pivots={mesh: 'origin'|'base'|'center'|EmptyName}.

origin = the rigid frame (location + rotation) of the mesh's first part; base/center = the bounding box of all its
parts measured in that frame (base = bottom centre), so the pivot moves with its rigid group (an opened lid keeps
the same mesh data); an Empty = its rigid world frame. merge and export read the result from the ledger."""
import json

import numpy as np

import bpy
from mathutils import Matrix

from .. import facets, ids, ledger, step
from ..step import Finding
from .freeze import rigid_split

MODES = ("origin", "base", "center")


def _local_box(parts, frame):
    inv = np.array(frame.inverted())
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for p in parts:
        n = len(p.data.vertices)
        if not n:
            continue
        co = np.empty(n * 3, dtype=np.float64)
        p.data.vertices.foreach_get("co", co)
        co = np.c_[co.reshape(-1, 3), np.ones(n)]
        pts = (co @ (inv @ np.array(p.matrix_world)).T)[:, :3]
        lo, hi = np.minimum(lo, pts.min(axis=0)), np.maximum(hi, pts.max(axis=0))
    return lo, hi


def compute(mode, parts):
    """Pivot matrix (rigid) for one export mesh."""
    if mode not in MODES:
        return rigid_split(bpy.data.objects[mode].matrix_world)[0]
    frame = rigid_split(parts[0].matrix_world)[0]
    if mode == "origin":
        return frame
    lo, hi = _local_box(parts, frame)
    c = (lo + hi) / 2.0
    t = (c[0], c[1], lo[2]) if mode == "base" else tuple(c)
    return frame @ Matrix.Translation(t)


def matrix(a, mesh):
    """The published pivot of export mesh `mesh` (None before the pivot step ran)."""
    rec = (ledger.current().step(a.uid, "pivot") or {}).get("data", {}).get("pivots", {}).get(mesh)
    if not rec:
        return None
    v = rec["matrix"]
    return Matrix([v[0:4], v[4:8], v[8:12], v[12:16]])


@step.register
class Pivot(step.Step):
    name = "pivot"
    version = 1
    pipeline = True
    order = 15
    after = ("plan",)
    reads = ("shape", "arrangement", "config")

    def input_key(self, ctx):
        a = ctx.asset
        empties = sorted({m for m in (a.config.get("pivots") or {}).values() if m not in MODES})
        objs = [bpy.data.objects.get(n) for n in empties]
        return facets.combine(step.default_input_key(ctx), facets.arrangement([o for o in objs if o is not None]),
                              json.dumps(empties))

    def run(self, ctx):
        a = ctx.asset
        plan = ctx.upstream("plan")["data"]
        cfg = a.config.get("pivots") or {}
        out, line = {}, []
        for m, rec in sorted(plan["meshes"].items()):
            mode = cfg.get(m, "origin")
            parts = [p for p in (ids.find(u) for u in rec["parts"]) if p is not None]
            if mode not in MODES and bpy.data.objects.get(mode) is None:
                ctx.findings.append(Finding("pivot", "error", m, f"pivot {mode!r} of {m} not found", None))
                continue
            if not parts:
                ctx.findings.append(Finding("pivot", "error", m, f"{m} has no parts", None))
                continue
            M = compute(mode, parts)
            out[m] = {"mode": mode, "matrix": [round(v, 7) + 0.0 for row in M for v in row]}
            line.append(f"{m} {mode}")
        ctx.data["pivots"] = out
        return ", ".join(line) or "no export meshes"
