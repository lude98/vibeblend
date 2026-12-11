"""Checks for AI-mesh intake assets (Runde 3c-1): scale, orientation, source, and what is left after cleaning. They
run only for assets that carry an intake record (checks.APPLIES); other assets neither run nor wait for them."""
import math

import numpy as np

from . import bakemaps, delight, ids, intake, ledger, refcompare, sizes
from .checks import F, check

SCALE_FIX = "intake dims=(x, y, z)"
FRAG_REMOVED_WARN = 0.005  # removed pieces above this share of the surface look like real parts
INTERNAL_REMOVED_WARN = 0.4  # hidden faces above this share of the surface: thin shells (0.2 start; CC0 lantern 32 %, cassette player 36 % are real)
TEXEL_RATIO = 0.5  # source texture px/m below this share of the target: presets add the detail (KI crate ~250 px/m)


def _longest(a):
    """Longest side (m) of the asset's parts in world space."""
    lo = hi = None
    for o in a.parts:
        if o.type != "MESH" or not o.data.vertices:
            continue
        n = len(o.data.vertices)
        co = np.empty(n * 3, np.float64)
        o.data.vertices.foreach_get("co", co)
        M = np.array(o.matrix_world, np.float64)
        co = co.reshape(n, 3) @ M[:3, :3].T + M[:3, 3]
        lo = co.min(0) if lo is None else np.minimum(lo, co.min(0))
        hi = co.max(0) if hi is None else np.maximum(hi, co.max(0))
    return 0.0 if lo is None else float((hi - lo).max())


def _scale_text(a, rec):
    size = rec.get("size") or {}
    notes = size.get("notes") or []
    how = size.get("how") or ""
    name = a.name
    long = _longest(a)
    if "unit" in notes:
        return f"{name}: a unit-cube export (longest {long:.3g} m, centred): pass dims= or height_m="
    if "implausible" in notes:
        return f"{name}: {long:.3g} m from the file: pass dims= or height_m="
    if how.startswith("table:"):
        found = sizes.lookup(name)
        return (f"{name}: scaled to the table row '{how[6:]}' ({(found[1] if found else long):.3g} m): "
                f"confirm with dims=")
    for n in notes:
        if n.startswith("dims_spread:"):
            return f"{name}: dims= ratios differ by {float(n.split(':')[1]):.0%}: the shape does not match the measures"
    for n in notes:
        if n.startswith("table_far:"):
            row = n.split(":")[1]
            found = sizes.lookup(name)
            return f"{name}: {long:.3g} m, the table row '{row}' says {(found[1] if found else long):.3g} m"
    return None


@check("intake.scale", "intake", "plan", applies=intake.is_intake)
def _scale(ctx):
    a = ctx.a
    text = _scale_text(a, intake.record(a) or {})
    if text:
        yield F("intake.scale", "warn", a.name, text, SCALE_FIX)


@check("intake.orient", "intake", "plan", applies=intake.is_intake)
def _orient(ctx):
    a = ctx.a
    rec = intake.record(a) or {}
    ties = rec.get("ties") or []
    if ties:
        yield F("intake.orient", "info", a.name,
                f"{a.name}: up {rec.get('up')} or {', '.join(ties)} stand as well: pass up=", "intake up=")
    elif rec.get("front_hint"):
        yield F("intake.orient", "info", a.name,
                f"{a.name}: a mirror plane says front {rec['front_hint']}: pass front=", "intake front=")


@check("intake.source", "intake", "plan", applies=intake.is_intake)
def _source(ctx):
    a = ctx.a
    rec = intake.record(a) or {}
    tool, parts = rec.get("tool"), []
    if not tool:
        parts.append(f"{a.name}: source tool unknown")
    if not rec.get("license"):
        parts.append(f"{a.name}: licence not given")
    if tool in intake.TOOLS and intake.TOOLS[tool] != "MIT":
        parts.append(f"{a.name}: {tool}: {intake.TOOLS[tool]}")
    if parts:
        yield F("intake.source", "info", a.name, "; ".join(parts), "intake tool=, license=")


def _parts(a):
    """[(part name, clean stats)] of the asset's parts that the clean step has processed."""
    rec = ((ledger.current().step(a.uid, "clean") or {}).get("data") or {}).get("parts") or {}
    return [(a.part_name(p), rec[ids.uid(p)]) for p in a.parts if ids.uid(p) in rec]


def _share(x, total):
    return x / total if total > 0 else 0.0


@check("intake.fragments", "intake", "clean", applies=intake.is_intake)
def _fragments(ctx):
    for name, s in _parts(ctx.a):
        if s.get("fragments_left", 0) > 0:
            share = _share(s.get("fragments_left_area", 0.0), s.get("area_in", 0.0))
            yield F("intake.fragments", "warn", name,
                    f"{name}: {s['fragments_left']} loose pieces kept ({share:.2%} of the surface)",
                    "clean fragments=0.001")
        elif _share(s.get("fragment_area", 0.0), s.get("area_in", 0.0)) > FRAG_REMOVED_WARN:
            share = _share(s["fragment_area"], s["area_in"])
            yield F("intake.fragments", "warn", name,
                    f"{name}: removed {s['fragments']} pieces = {share:.1%} of the surface: real parts?",
                    "clean fragments=0.0001")


@check("intake.internal", "intake", "clean", applies=intake.is_intake)
def _internal(ctx):
    for name, s in _parts(ctx.a):
        if s.get("internal_left", 0) > 0:
            yield F("intake.internal", "warn", name,
                    f"{name}: {s['internal_left']} faces no ray from outside reaches "
                    f"({s.get('internal_left_area', 0.0):.2g} m\u00b2)", "clean internal=True")
        elif _share(s.get("internal_area", 0.0), s.get("area_in", 0.0)) > INTERNAL_REMOVED_WARN:
            share = _share(s["internal_area"], s["area_in"])
            yield F("intake.internal", "warn", name,
                    f"{name}: {share:.0%} of the surface removed as hidden: thin shells?", "clean internal=False")


@check("intake.holes", "intake", "clean", applies=intake.is_intake)
def _holes(ctx):
    for name, s in _parts(ctx.a):
        if s.get("holes_left", 0) > 0:
            mm = s.get("longest_border_m", 0.0) * 1000.0
            yield F("intake.holes", "info", name,
                    f"{name}: {s['holes_left']} open borders left, longest {mm:.0f} mm",
                    f"clean holes_mm={math.ceil(mm * 1.2)}")


@check("intake.manifold", "intake", "clean", applies=intake.is_intake)
def _manifold(ctx):
    for name, s in _parts(ctx.a):
        if s.get("nonmanifold", 0) > 0:
            yield F("intake.manifold", "error", name,
                    f"{name}: {s['nonmanifold']} non-manifold edges after cleaning", "clean remesh=True")


@check("intake.light", "intake", "bake", applies=intake.is_intake)
def _light(ctx):
    a = ctx.a
    rec = ctx.bake_recs.get(bakemaps.compose_key("basecolor", "main")) or {}
    d = rec.get("delight")
    if not d:
        return
    k, r, s = d.get("k", 0.0), d.get("r", 0.0), d.get("applied", 0.0)
    if s > 0:
        yield F("intake.light", "info", a.name,
                f"{a.name}: light removed from the base colour (k {k:.2g}, r {r:.2g}, strength {s:.2g})")
    elif r >= delight.LIGHT_R and k >= delight.K_MIN:
        yield F("intake.light", "warn", a.name,
                f"{a.name}: base colour follows AO (k {k:.2g}, r {r:.2g}): baked-in light", "bake delight='auto'")


@check("intake.texel", "intake", "plan", applies=intake.is_intake)
def _texel(ctx):
    a = ctx.a
    src = refcompare._texel([p for p in a.parts if p.type == "MESH"])
    if src and ctx.texel and src < TEXEL_RATIO * ctx.texel:
        yield F("intake.texel", "info", a.name,
                f"{a.name}: the source texture gives {src:.0f} px/m, the target is {ctx.texel:.0f}: "
                f"presets add the detail ('texture': 'projected')", "texture materials=")
