"""Real-world size of an imported (AI) asset: explicit dims / height_m, else the file, else a size table by name.

numpy only, no bpy: loadable by path. Thresholds are named constants (see "Schwellen und Eichung" in the plan).
SIZES mirrors the rows of skills/blender/reference/real-props.md "## Real measures" that have one longest number
(tests.test_intake_math.Sizes keeps the two in step).
"""
import re

import numpy as np

PROP_MIN = 0.02     # m: a longest side below this is not a prop (row PROP_MIN, PROP_MAX)
PROP_MAX = 5.0      # m: ... and above this neither
UNIT_TOL = 0.005    # longest side within this of 1 or 2 (unit-cube exports such as TRELLIS [-1, 1])
CENTRE_TOL = 0.01   # box centre within this share of the longest side of the origin
DIMS_TOL = 0.10     # spread of the per-axis ratios for dims=(x, y, z)
TABLE_TOL = 1.5     # file size vs table row: further apart is reported

# match words -> (longest side in m, first cell of the row in real-props.md)
SIZES = {
    "claw hammer": (0.33, "claw hammer 16 oz"),
    "sledgehammer": (0.9, "sledgehammer 4 kg"),
    "wrench": (0.17, "combination wrench 13 mm"),
    "crowbar": (0.6, "crowbar"),
    "shovel": (1.15, "shovel"),
    "knife": (0.33, "chef's knife"),
    "sword": (0.95, "arming sword"),
    "shield": (0.8, "round shield"),
    "pistol": (0.2, "pistol (full size)"),
    "jerry can": (0.47, "jerry can 20 l"),
    "jerrycan": (0.47, "jerry can 20 l"),
    "ammo box": (0.305, "ammo box (.50 cal)"),
    "barrel": (0.88, "oil drum 200 l"),
    "drum": (0.88, "oil drum 200 l"),
    "pallet": (1.2, "euro pallet"),
    "extinguisher": (0.56, "fire extinguisher 6 kg"),
    "bottle": (0.245, "beer bottle 0.5 l"),
    "mug": (0.095, "coffee mug"),
    "chair": (0.9, "chair"),
    "door": (2.01, "interior door (DE)"),
    "cone": (0.75, "traffic cone"),
    "smartphone": (0.15, "smartphone"),
    "phone": (0.15, "smartphone"),
}


def _words(name):
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name))
    return set(re.sub(r"[^A-Za-z]+", " ", s).lower().split())


def lookup(name):
    """(row, longest side in m) of the table entry whose words are all in the name, else None. The name is split
    into lower-case words (camelCase, '_', '-', digits); the entry with the most words wins."""
    if not name:
        return None
    have = _words(name)
    best = None
    for key, (m, row) in SIZES.items():
        w = set(key.split())
        if w <= have and (best is None or len(w) > best[0]):
            best = (len(w), row, m)
    return None if best is None else (best[1], best[2])


def unit_cube(lo, hi):
    """True when the box looks like a unit-cube export: longest side 1 or 2 (UNIT_TOL), centred on the origin."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    longest = float(np.max(hi - lo))
    centre = (lo + hi) / 2.0
    if min(abs(longest - 1.0), abs(longest - 2.0)) > UNIT_TOL:
        return False
    return bool(np.max(np.abs(centre)) <= CENTRE_TOL * longest)


def decide(ext, dims=None, height_m=None, name=None, unit=False):
    """Scale factor file -> metres from the normalized extents ext (x, y, z):
    {"factor", "how": "height_m"|"dims"|"file"|"table:<row>", "notes": [...]}. Raises ValueError on bad input."""
    ext = np.asarray(ext, float)
    if ext.shape != (3,) or not np.all(ext > 0.0):
        raise ValueError("mesh has no extent")
    notes = ["unit"] if unit else []
    row = lookup(name)
    longest = float(ext.max())
    if height_m is not None:
        factor, how = float(height_m) / float(ext[2]), "height_m"
    elif dims is not None:
        d = np.asarray(dims, float)
        if d.ndim == 0:
            factor = float(d) / longest
        else:
            r = d / ext
            factor = float(np.median(r))
            spread = float(r.max() / r.min() - 1.0)
            if spread > DIMS_TOL:
                notes.append("dims_spread:%.2f" % spread)
        how = "dims"
    elif unit or not PROP_MIN <= longest <= PROP_MAX:
        if row is not None:
            factor, how = row[1] / longest, "table:" + row[0]
        else:
            factor, how = 1.0, "file"
    else:
        factor, how = 1.0, "file"
    final = longest * factor
    if how == "file" and not PROP_MIN <= final <= PROP_MAX:
        notes.append("implausible")
    if row is not None and not how.startswith("table:"):
        ratio = max(final, row[1]) / max(min(final, row[1]), 1e-30)
        if ratio > TABLE_TOL:
            notes.append("table_far:%s:%.2g" % (row[0], ratio))
    return {"factor": factor, "how": how, "notes": notes}
