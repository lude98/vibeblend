"""Bake comparison by render (spec 16): the low with its baked normal map against the reference it was baked from
(the high for highlow, the bevel shader for bevelbake), attributed to part and UV island by an id render.

The worker (kind 'bakecmp') renders, per view, emission images in EXR: world normals of the lows with their map,
the same for the reference, and the ids (part + 1, island + 1, 1 + facing). It stores per view an .npz with the
angle between both normals, the ids, the facing (cosine between the low's true normal and the view) and a grey
shading of the low for qa_view. stats() counts an island's pixels in every view that sees them at least FACING_COUNT
frontally, so a curved island (a tube unrolled into one strip) is judged piece by piece where each piece faces the
camera; an island no view sees that frontally counts in its most frontal view. Grazing views show parallax between a
normal map and geometry that no bake can avoid. Pixels next to another id are dropped (one pixel erosion), as are
pixels facing the camera less than FACING_MIN, and pixels where the reference shows another part than the low (a
reference thinner than its low reveals what lies behind it: the wall next to a rope knot). A pixel's angle is the
closest match
within a tolerance, both ways (low to reference and back): 1 px plus the parallax of the part's relief (the
high's distance from the low) at the view angle, at most TOL_MAX. A crease a few pixels off at a slant (rope strands,
plank joints) is no bake error, a feature missing from the map still is. Where the worker knows the bake rays (a
highlow part without a cage object) it casts each pixel's ray again: the low pixel shows the normal of the high point
the ray hit, which the camera sees shift_px() away. Pixels shifted more than PARALLAX_PX are not counted, however
deep the relief: there the render compares two different points of the high (a groove between knot strands seen at a
slant), which no normal map can match."""
import math

import numpy as np

VERSION = 7  # 7: pixels shifted by parallax beyond PARALLAX_PX are not counted
DEV_DEG = 15.0        # a pixel deviates when the normals differ by more than this
FACING_MIN = 0.55     # about 57 degrees: every face orientation has a view at least this frontal
FACING_COUNT = 0.75   # about 41 degrees: a pixel counts in every view that sees it at least this frontally
FACING_FRONT = 0.9    # about 26 degrees: relief a map bridges shows little parallax here (qa: parallax or not)
MIN_PX, MAX_PX = 128, 768
PX_PER_TEXEL = 1.0
ISO_VIEWS = (("iso_fr", (-1.0, 1.0, -1.0)), ("iso_bl", (1.0, -1.0, -1.0)))
KEY_DEG = 30.0
TOL_MAX = 3          # registration tolerance cap (px)
PARALLAX_PX = 1.0    # a pixel counts while the high point its ray hit shows at most this far off (px)


def _unit(v):
    v = np.asarray(v, dtype=float)
    return v / max(float(np.linalg.norm(v)), 1e-12)


def _fl(v):
    return [float(x) for x in v]


def views(lo, hi):
    """The 6 axis views of lightcheck plus two isometric ones (+Z up, size 1.15 x the largest projected extent),
    each with its key light ('lights': {'key': travel direction})."""
    from . import lightcheck
    out = lightcheck.views(lo, hi)
    lo, hi = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
    centre = (lo + hi) / 2.0
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    kd = math.radians(KEY_DEG)
    for name, d in ISO_VIEWS:
        f = _unit(d)
        u = _unit(np.array([0.0, 0.0, 1.0]) - f[2] * f)
        r = np.cross(f, u)
        pr, pu = corners @ r, corners @ u
        size = 1.15 * max(float(pr.max() - pr.min()), float(pu.max() - pu.min()), 1e-6)
        key = _unit(-f * math.cos(kd) + _unit(r + u) * math.sin(kd))
        out.append({"name": name, "center": _fl(centre), "forward": _fl(f), "right": _fl(r), "up": _fl(u),
                    "size": float(size), "lights": {"key": _fl(-key)}})
    return out


def render_px(ctx, size):
    """Render resolution: about one pixel per texel of the achieved UV density (densest texture set) over the
    largest view, within [MIN_PX, MAX_PX]."""
    from . import uvchecks
    dens = []
    for t, objs in uvchecks._texsets(ctx).items():
        rec = ctx.uv.get(t) or {}
        if not rec.get("res"):
            continue
        w, h = rec["res"]
        isls = [i for o in objs for i in uvchecks._islands(ctx, o)[0] if i.geo > 1e-9]
        geo = sum(i.geo for i in isls)
        if geo:
            dens.append((sum(abs(i.signed) for i in isls) * w * h / geo) ** 0.5)
    d = max(dens) if dens else MIN_PX / max(size, 1e-6)
    return int(min(MAX_PX, max(MIN_PX, round(d * size * PX_PER_TEXEL))))


def _closest(a, b, b_valid, t):
    """Per pixel the smallest angle (deg) between a and the valid b within t pixels."""
    h, w = b_valid.shape
    pb, pv = np.pad(b, ((t, t), (t, t), (0, 0))), np.pad(b_valid, t)
    best = np.full((h, w), -1.0)
    for dy in range(-t, t + 1):
        for dx in range(-t, t + 1):
            sl = (slice(t + dy, t + dy + h), slice(t + dx, t + dx + w))
            best = np.maximum(best, np.where(pv[sl], (a * pb[sl]).sum(-1), -1.0))
    return np.degrees(np.arccos(np.clip(best, -1.0, 1.0)))


def tolerance(ids_, relief, px_per_m):
    """Per-pixel registration tolerance (px) from the id render: 1 + relief[part] (m) * tan(view angle) * px_per_m,
    within 1..TOL_MAX; relief: per part index, the depth of its high below or above the low (0 without a high)."""
    part = np.clip(np.rint(ids_[..., 0]).astype(np.int64) - 1, 0, max(len(relief) - 1, 0))
    rel = np.asarray(list(relief) or [0.0], dtype=np.float64)[part]
    f = np.clip(ids_[..., 2] - 1.0, 0.05, 1.0)
    tan = np.sqrt(np.maximum(0.0, 1.0 - f * f)) / f
    return np.clip(1 + np.rint(rel * tan * float(px_per_m)), 1, TOL_MAX).astype(np.int8)


def shift_px(p, hit, forward, px_per_m):
    """Per pixel (n x 3 world positions): how far (px) the camera along forward sees the high point hit, which the
    bake ray from the low point p found, from p; 0 where the ray found nothing (NaN in hit)."""
    d = np.asarray(hit, dtype=np.float64) - np.asarray(p, dtype=np.float64)
    f = _unit(forward)
    d = d - (d @ f)[:, None] * f
    out = np.linalg.norm(d, axis=-1) * float(px_per_m)
    return np.where(np.isfinite(out), out, 0.0)


def frame(low, ref, ids_, light, tol=None, refid=None, shift=None):
    """Per-view arrays from the renders (h x w x 4, top row first): angle (deg), part, island (-1 none), facing,
    shade (uint8 grey of the low's normals under the key light), valid (all three cover the pixel and, with refid,
    the render of the reference's part + 1, the reference shows the low's part there). tol: per-pixel tolerance
    (tolerance()), 1 px everywhere when None. shift: per-pixel parallax (shift_px(), 0 where unknown)."""
    def nrm(img):
        v = img[..., :3].astype(np.float64) * 2.0 - 1.0
        return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)
    nl, nr = nrm(low), nrm(ref)
    valid = (low[..., 3] > 0.999) & (ref[..., 3] > 0.999) & (ids_[..., 3] > 0.999)
    if refid is not None:
        valid &= (refid[..., 3] > 0.999) & (np.rint(refid[..., 0]) == np.rint(ids_[..., 0]))
    rv, lv = ref[..., 3] > 0.999, low[..., 3] > 0.999
    tol = np.ones(valid.shape, dtype=np.int8) if tol is None else tol
    ang = np.zeros(valid.shape)
    for t in range(1, int(tol.max()) + 1):
        sel = tol == t
        if sel.any():
            ang[sel] = np.maximum(_closest(nl, nr, rv, t), _closest(nr, nl, lv, t))[sel]
    part = np.where(valid, np.rint(ids_[..., 0]) - 1, -1).astype(np.int16)
    isl = np.where(valid, np.rint(ids_[..., 1]) - 1, -1).astype(np.int16)
    facing = np.where(valid, ids_[..., 2] - 1.0, -1.0)
    to_light = -_unit(light)
    shade = np.clip(0.25 + 0.75 * np.maximum(0.0, nl @ to_light), 0.0, 1.0)
    shade = np.where(low[..., 3] > 0.5, shade, 0.0)
    shift = np.zeros(valid.shape) if shift is None else np.asarray(shift, dtype=np.float64)
    return {"angle": np.where(valid, ang, 0.0).astype(np.float16), "part": part, "isl": isl,
            "facing": facing.astype(np.float16), "shade": np.rint(shade * 255).astype(np.uint8), "valid": valid,
            "shift": np.where(valid, np.minimum(shift, 255.0), 0.0).astype(np.float16)}


def save(path, fr):
    with open(path, "wb") as fh:
        np.savez_compressed(fh, **fr)


def load(path):
    with np.load(path) as z:
        return {k: z[k] for k in z.files}


def _interior(part, isl):
    """Pixels whose 8 neighbours carry the same part and island (one pixel erosion of every id region)."""
    h, w = part.shape
    key = (part.astype(np.int32) + 1) * 65536 + (isl.astype(np.int32) + 1)
    p = np.pad(key, 1, constant_values=-1)
    out = key >= 65536
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            out &= p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] == key
    return out


def counted(fr, counted_parts):
    """Mask of the pixels stats() counts in one view."""
    m = fr["valid"] & _interior(fr["part"], fr["isl"]) & (fr["facing"].astype(np.float32) >= FACING_MIN)
    m &= fr["isl"] >= 0
    if "shift" in fr:
        m &= fr["shift"].astype(np.float32) <= PARALLAX_PX
    return m & np.isin(fr["part"], np.asarray(sorted(counted_parts), dtype=np.int16))


def stats(frames, counted_parts):
    """{(part, island): {'px', 'dev', 'p95', 'view', 'front_px', 'front_dev'}} from {view: frame}: an island's
    pixels in every view whose facing reaches FACING_COUNT; an island without such pixels in its most frontal view
    (highest mean facing, then most pixels). 'view': the view with the most counted pixels (qa_view shows it).
    front_*: the counted pixels at least FACING_FRONT frontal, where relief shows almost no parallax."""
    best, good = {}, {}
    for name, fr in frames.items():
        m = counted(fr, counted_parts)
        if not m.any():
            continue
        p, i = fr["part"][m].astype(np.int64), fr["isl"][m].astype(np.int64)
        ang, fac = fr["angle"][m].astype(np.float64), fr["facing"][m].astype(np.float64)
        key = p * 65536 + i
        for k in np.unique(key):
            sel = key == k
            a, f = ang[sel], fac[sel]
            kk = (int(k // 65536), int(k % 65536))
            cand = (float(f.mean()), int(sel.sum()))
            if kk not in best or cand > best[kk][0]:
                best[kk] = (cand, a, f, name)
            g = f >= FACING_COUNT
            if g.any():
                good.setdefault(kk, []).append((a[g], f[g], name))
    out = {}
    for kk, (_c, a, f, name) in best.items():
        if kk in good:
            a, f = (np.concatenate([t[j] for t in good[kk]]) for j in (0, 1))
            name = max(good[kk], key=lambda t: t[0].size)[2]
        front = f >= FACING_FRONT
        out[kk] = {"px": int(a.size), "dev": int((a > DEV_DEG).sum()), "p95": round(float(np.percentile(a, 95)), 1),
                   "view": name, "front_px": int(front.sum()), "front_dev": int((a[front] > DEV_DEG).sum())}
    return out
