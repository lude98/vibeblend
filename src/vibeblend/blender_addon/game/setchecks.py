"""Cross-asset checks over a set of assets (spec 3b item 12): texel density, unit mix-ups, pivot convention and export
names. Reads only ledger records and the parts' bounding boxes; every finding is a hint, fixed by a config change."""
import os
import statistics
from collections import Counter

import numpy as np

from . import checks, ledger
from .step import Action, Finding

SPREAD = (0.6, 1.67)                       # texel density vs the set median: outside = a visible sharpness jump
UNIT_FACTORS = (100.0, 2.54, 3.281, 39.37)  # m/cm, inch/cm, feet/m, inch/m
UNIT_TOL = 0.1                             # relative tolerance around a unit factor
SCALE_RATIO = 20.0                         # size ratios below this are a design choice, not a unit mix-up
SEV = ("error", "warn", "info")


def _data(L, a, key):
    return (L.step(a.uid, key) or {}).get("data") or {}


def facts(a):
    """What the set checks need from one asset: name, texel (px/m, median of its texture sets or None), size (largest
    edge of the parts in m), pivots {mesh: mode}, meshes (export mesh names), out (export folder of its engine)."""
    from .steps import export
    L = ledger.current()
    cfg = a.config
    dens = [v.get("density") for v in (_data(L, a, "unwrap").get("uv") or {}).values() if v.get("density")]
    lo, hi = checks.world_box(a.parts)
    size = float(np.max(hi - lo)) if np.all(np.isfinite(lo)) else 0.0
    meshes = _data(L, a, "plan").get("meshes") or {}
    engine = cfg.get("engine") or "unreal"
    out = _data(L, a, f"export/{engine}").get("out") or cfg.get("out") or export.default_out(a, engine)
    return {"name": a.name, "texel": float(statistics.median(dens)) if dens else None, "size": size,
            "pivots": {m: r.get("pivot", "origin") for m, r in meshes.items()}, "meshes": list(meshes), "out": out, "prefix": a.prefix}


def _f(fid, severity, where, text, fix=None, action=None):
    return Finding(f"set.{fid}", severity, where, text, fix, action)


def _texel(fs):
    have = [f for f in fs if f["texel"]]
    if len(have) < 2:
        return []
    med = statistics.median(f["texel"] for f in have)
    out = []
    for f in have:
        if not SPREAD[0] <= f["texel"] / med <= SPREAD[1]:
            out.append(_f(f"texel:{f['name']}", "warn", f["name"],
                          f"{f['texel']:.0f} px/m vs {med:.0f} (set median)",
                          f"vb.asset('#{f['name']}', texel={round(med)})", Action("asset", "texel", round(med))))
    return out


def _scale(fs):
    have = [f for f in fs if f["size"] > 0]
    if len(have) < 2:
        return []
    med = statistics.median(f["size"] for f in have)
    out = []
    for f in have:
        ratio = f["size"] / med
        big = max(ratio, 1.0 / ratio)
        if big >= SCALE_RATIO:
            hit = next((u for u in UNIT_FACTORS if abs(big / u - 1.0) <= UNIT_TOL), None)
            if hit is not None:
                out.append(_f(f"scale:{f['name']}", "warn", f["name"],
                              f"{f['size']:.3g} m, {big:.3g} x the set median: units?"))
    return out


def _pivot(fs):
    modes = Counter(m for f in fs for m in f["pivots"].values())
    if not modes:
        return []
    top = max(modes.values())
    common = "origin" if modes.get("origin") == top else sorted(k for k, v in modes.items() if v == top)[0]
    out = []
    for f in fs:
        odd = {m: common for m, p in f["pivots"].items() if p != common}
        if odd:
            now = ", ".join(m + "=" + f["pivots"][m] for m in odd)
            out.append(_f(f"pivot:{f['name']}", "warn", f["name"],
                          f"pivot {now} vs {common} elsewhere in the set",
                          f"vb.asset('#{f['name']}', pivots={odd!r})", Action("asset", "pivots", odd)))
    return out


def _naming(fs):
    out, seen = [], {}
    for f in fs:
        folder = os.path.normcase(os.path.abspath(f["out"]))
        for m in f["meshes"]:
            seen.setdefault((folder, m), []).append((f["name"], f["out"]))
    reported = set()
    for (folder, m), who in sorted(seen.items()):
        names = sorted({n for n, _ in who})
        if len(names) > 1 and m not in reported:
            reported.add(m)
            out.append(_f(f"naming:{m}", "error", m, f"{m} in {' and '.join(names)}, both export to {who[0][1]}: "
                          "one overwrites the other"))
    # each asset is judged by its own prefix: SM_ for a static prop, SK_ for a jointed one (not an outlier)
    pre = lambda f: f.get("prefix", "SM_")  # noqa: E731
    sm = [f for f in fs if f["meshes"] and all(m.startswith(pre(f)) for m in f["meshes"])]
    other = [f for f in fs if f["meshes"] and not all(m.startswith(pre(f)) for m in f["meshes"])]
    if sm and other:
        bad = ", ".join(f["name"] + " (" + ", ".join(m for m in f["meshes"] if not m.startswith(pre(f))) + ")"
                        for f in other)
        out.append(_f("naming:prefix", "warn", "prefix",
                      f"meshes without the {pre(sm[0])} prefix the rest of the set uses: {bad}"))
    return out


def run(assets):
    """Findings over the whole set, errors first then by id; fewer than two assets: none."""
    if len(assets) < 2:
        return []
    fs = [facts(a) for a in assets]
    found = _texel(fs) + _scale(fs) + _pivot(fs) + _naming(fs)
    return sorted(found, key=lambda x: (SEV.index(x.severity), x.id))
