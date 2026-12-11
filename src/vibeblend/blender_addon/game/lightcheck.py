"""Light-difference comparison for the engine material check (numpy, no bpy).

Engine and Blender render the asset under four grazing lights (h+/h-, v+/v-, 20 degrees above the facing surface)
and one key light. Under a grazing light the normal map's slopes change the brightness strongly. Per grazing light,
divided by the same renderer's key image (albedo and its texture filtering cancel) and by Blender's ratio without
the normal map (geometric shading cancels), high-passed so per-face constant tilts drop out, the normal map's effect
must reappear in the engine with the same sign: a flipped green channel, a missing or non-normal-map texture shows as
correlation <= 0 or as missing detail.
Brightness ratios between albedo regions under the key light catch colour-space errors (sRGB vs linear).
Gloss: a sixth light 'spec' shines from the camera, the mirror direction of the facing surface: its highlight against
the key light (30 degrees off, highlight 15 degrees off) grows as roughness falls and with metallic. Per region of
Blender's roughness and metallic passes the median log2(I_spec / I_key) must match (renderer-independent: within one
renderer exposure and albedo cancel); a roughness or metallic input that is not wired shows as a shinier or duller
region. Very glossy regions are capped at GLOSS_CAP (the peak height depends on the light's size).
Images are float32 arrays (h, w, c), linear, top row first; on disk as .f32: b"VBF1", uint32 w, h, c (LE), data."""
import math
import struct

import numpy as np

LIGHTS = ("h+", "h-", "v+", "v-")  # grazing lights; the key light serves the brightness ratios
GRAZE_DEG = 20.0
KEY_DEG = 30.0
MIN_PX = 50
MIN_CORR = 0.5
MIN_AMP = 0.1          # engine detail weaker than this share of Blender's counts as missing
DETAIL_FLOOR = 0.02    # relative detail ~ tan(slope)/tan(20 deg): 0.02 ~ a 0.4 degree normal tilt
HP_PX = 6              # high-pass window radius (px): wider than the detail, narrower than a face
EDGE_G, EDGE_PX = 0.05, 3  # rho_flat changing > 5 %/px is a geometric or shadow edge; excluded +- 3 px
REGION_PX = 200
MAX_LOG2 = 0.5
DARK_B, DARK_E = 0.05, 0.15
GLOSS_LOG2 = 1.0       # region median of log2(I_spec / I_key): engine within a factor 2 of Blender
GLOSS_CAP = 4.0        # highlight 16x the key light or more: 'very glossy', compared up to here


def write_f32(path, arr):
    a = np.ascontiguousarray(arr, dtype="<f4")
    if a.ndim == 2:
        a = a[..., None]
    h, w, c = a.shape
    with open(path, "wb") as f:
        f.write(b"VBF1" + struct.pack("<III", w, h, c))
        f.write(a.tobytes())


def read_f32(path):
    with open(path, "rb") as f:
        magic, w, h, c = struct.unpack("<4sIII", f.read(16))
        if magic != b"VBF1":
            raise ValueError(f"{path}: not a VBF1 image")
        a = np.frombuffer(f.read(), dtype="<f4")
    if a.size != w * h * c:
        raise ValueError(f"{path}: {a.size} values, header says {w}x{h}x{c}")
    return a.reshape(h, w, c).astype(np.float32)


def _unit(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def _fl(v):
    return [float(round(x, 9)) + 0.0 for x in v]


AXIS_VIEWS = (  # name, forward (camera looks along), up; right = forward x up
    ("front", (0, 1, 0), (0, 0, 1)), ("back", (0, -1, 0), (0, 0, 1)),
    ("left", (1, 0, 0), (0, 0, 1)), ("right", (-1, 0, 0), (0, 0, 1)),
    ("top", (0, 0, -1), (0, 1, 0)), ("bottom", (0, 0, 1), (0, -1, 0)))


def views(bbox_min, bbox_max):
    """The 6 axis views of a bounding box (Blender coordinates): orthographic, size = 1.15 x the largest projected
    extent; lights as travel directions: four grazing lights 20 degrees above the facing surface (h+/h- from the
    view's right/left, v+/v- from above/below), a key light from the camera turned 30 degrees to the upper right and
    'spec' straight from the camera (the facing surface's mirror direction: the gloss check)."""
    lo, hi = np.asarray(bbox_min, dtype=float), np.asarray(bbox_max, dtype=float)
    centre, ext = (lo + hi) / 2.0, hi - lo
    g, kd = math.radians(GRAZE_DEG), math.radians(KEY_DEG)
    out = []
    for name, f, u in AXIS_VIEWS:
        f, u = np.asarray(f, dtype=float), np.asarray(u, dtype=float)
        r = np.cross(f, u)
        size = 1.15 * max(abs(float(ext @ r)), abs(float(ext @ u)), 1e-6)
        n = -f  # the facing surface's normal, towards the camera

        def src(axis, sign):
            return _unit(sign * axis * math.cos(g) + n * math.sin(g))
        sources = {"h+": src(r, 1), "h-": src(r, -1), "v+": src(u, 1), "v-": src(u, -1),
                   "key": _unit(n * math.cos(kd) + _unit(r + u) * math.sin(kd)), "spec": _unit(n)}
        out.append({"name": name, "center": _fl(centre), "forward": _fl(f), "right": _fl(r), "up": _fl(u),
                    "size": float(size), "lights": {k: _fl(-s) for k, s in sources.items()}})
    return out


def _lum(img):
    a = np.asarray(img, dtype=np.float32)
    if a.ndim == 2:
        return a
    if a.shape[2] >= 3:
        return a[..., 0] * 0.2126 + a[..., 1] * 0.7152 + a[..., 2] * 0.0722
    return a[..., 0]


def _erode(m, r):
    if r <= 0:
        return m
    h, w = m.shape
    p = np.pad(m, r, constant_values=False)
    out = np.ones_like(m)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out &= p[r + dy:r + dy + h, r + dx:r + dx + w]
    return out


def _p99(v):
    v = v[np.isfinite(v)]
    return float(np.percentile(v, 99)) if v.size else 0.0


def _corr(a, b):
    a, b = a - a.mean(), b - b.mean()
    d = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
    return float((a * b).sum()) / d if d > 0 else 0.0


def _box(a, r):
    """Sum over the (2r+1)^2 window around each pixel (zero outside), via an integral image."""
    p = np.pad(np.asarray(a, dtype=np.float64), ((r + 1, r), (r + 1, r)))
    c = p.cumsum(0).cumsum(1)
    n = 2 * r + 1
    return c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]


def _highpass(x, m, r=HP_PX):
    """x minus its mean over the masked window: removes per-face constant tilts (an 8-bit flat normal is 128/255),
    keeps local detail; pixels outside m do not leak in."""
    den = _box(m, r)
    num = _box(np.where(m, x, 0.0), r)
    return np.where(m, x - num / np.maximum(den, 1.0), 0.0)


def _kth(v, k):
    """The k-th largest value (amplitude of the strongest k pixels: small detail areas count)."""
    return float(np.partition(v, len(v) - k)[len(v) - k]) if len(v) >= k else 0.0


def _dilate(m, r):
    return _box(m, r) > 0.5 if r > 0 else m


def _normal(e, b, inside):
    """Per grazing light L, against the same renderer's key light K: rho = I_L / I_K (albedo and its texture
    filtering cancel inside each renderer). Blender detail r_b = rho_b / rho_flat, engine r_e = rho_e / rho_flat
    (rho_flat from the renders with normal-map strength 0: geometric shading cancels; the engine's light ratio is one
    constant), both high-passed over the pixels both lights light in all renders, minus edges of rho_flat (bevels,
    shadow borders: engines shade them differently); correlation over the pixels where |r_b| exceeds 10 % of its
    detail amplitude. Per light, not per pair: detail that one light of a pair leaves in shadow is still checked."""
    res = {"h": None, "v": None, "px": 0, "corr": {}, "amp": {}}
    bad = []
    fk, bk, ek = _lum(b["key_flat"]), _lum(b["key"]), _lum(e["key"])
    for ln in LIGHTS:
        fl, bl, el = _lum(b[ln + "_flat"]), _lum(b[ln]), _lum(e[ln])
        lit = inside.copy()
        for img in (fl, fk, bk, el, ek):
            v = img[lit & (img > 0)]
            lit &= img > 0.05 * (_p99(v) if v.size else 0.0)
        if lit.sum() < MIN_PX:
            continue
        rho_flat = np.where(lit, fl / np.maximum(fk, 1e-12), 1.0)
        gy, gx = np.gradient(np.log(np.maximum(rho_flat, 1e-12)))
        use = lit & ~_dilate(lit & (np.hypot(gx, gy) > EDGE_G), EDGE_PX)
        if use.sum() < MIN_PX:
            continue
        r_b = _highpass(np.where(use, bl / np.maximum(bk, 1e-12) / rho_flat, 0.0), use)
        amp_b = _kth(np.abs(r_b[use]), MIN_PX)
        if amp_b <= DETAIL_FLOOR:
            continue  # no normal-map detail under this light
        det = use & (np.abs(r_b) > 0.1 * amp_b)
        if det.sum() < MIN_PX:
            continue
        q = np.where(use, el / np.maximum(ek, 1e-12) / rho_flat, 0.0)
        rest = use & ~det
        c = float(np.median(q[rest] if rest.any() else q[use]))
        r_e = _highpass(q / max(c, 1e-12), use)
        amp = float(r_e[det].std()) / max(float(r_b[det].std()), 1e-20)
        corr = _corr(r_e[det], r_b[det]) if amp >= MIN_AMP else 0.0
        res["corr"][ln], res["amp"][ln] = round(corr, 4), round(amp, 4)
        res["px"] += int(det.sum())
        if corr < MIN_CORR:
            bad.append(f"{ln}: detail correlation {corr:.2f}" + (" (engine shows no detail)" if amp < MIN_AMP else ""))
    for axis in ("h", "v"):
        got = [res["corr"][ln] for ln in (axis + "+", axis + "-") if ln in res["corr"]]
        res[axis] = min(got) if got else None
    res["result"] = "skipped" if not res["corr"] else ("fail" if bad else "pass")
    res["why"] = "no normal detail" if not res["corr"] else "; ".join(bad)
    return res


def _ratios(e, b, inside):
    alb = np.asarray(b["albedo"], dtype=np.float32)
    alb = alb[..., :3] if alb.ndim == 3 and alb.shape[2] >= 3 else _lum(alb)[..., None]
    q = np.round(alb / 0.05).astype(np.int32)
    keys = q[..., 0] * 1000003 + (q[..., 1] if q.shape[2] > 1 else 0) * 1009 + (q[..., 2] if q.shape[2] > 2 else 0)
    kb, ke = _lum(b["key"]), _lum(e["key"])
    regions = []
    for val in np.unique(keys[inside & (q.max(axis=2) > 0)]):  # albedo 0 (metal): specular only, no colour space
        m = _erode(inside & (keys == val), 1)
        if m.sum() >= REGION_PX:
            regions.append((float(np.median(kb[m])), float(np.median(ke[m])), int(m.sum())))
    res = {"regions": [], "result": "skipped", "why": "fewer than two albedo regions"}
    if len(regions) < 2:
        return res
    regions.sort(reverse=True)
    b0, e0 = regions[0][0], regions[0][1]
    bad = []
    for bv, ev, n in regions:
        rb, re_ = bv / b0 if b0 > 0 else 0.0, ev / e0 if e0 > 0 else 0.0
        entry = {"px": n, "blender": round(rb, 4), "engine": round(re_, 4)}
        if rb < DARK_B:
            if re_ >= DARK_E:
                bad.append(f"dark region ({n} px) at {re_:.2f} of the brightest, expected < {DARK_E}")
        else:
            lg = abs(math.log2(max(re_, 1e-6) / rb))
            entry["log2"] = round(lg, 3)
            if lg > MAX_LOG2:
                bad.append(f"region ({n} px) at {re_:.2f} of the brightest, Blender {rb:.2f}")
        res["regions"].append(entry)
    res["result"], res["why"] = ("fail", "; ".join(bad)) if bad else ("pass", "")
    return res


def _gloss(e, b, inside):
    """Per region of Blender's roughness / metallic passes (b['roughness'], b['metallic']; without them: albedo
    regions): median log2(I_spec / I_key) in each renderer over the pixels the key light lights in both; capped at
    GLOSS_CAP. A region off by more than GLOSS_LOG2 fails with the likely cause."""
    res = {"regions": [], "result": "skipped", "why": "no spec render"}
    if "spec" not in e or "spec" not in b:
        return res
    if "roughness" in b and "metallic" in b:
        rough, metal = _lum(b["roughness"]), _lum(b["metallic"])
        keys = np.round(rough / 0.1).astype(np.int32) * 2 + (metal > 0.5)

        def name(m):
            return f"roughness {np.median(rough[m]):.2f}" + (", metal" if np.median(metal[m]) > 0.5 else "")
    else:
        alb = _lum(b["albedo"])
        keys = np.round(alb / 0.05).astype(np.int32)

        def name(m):
            return f"albedo {np.median(alb[m]):.2f}"
    sb, kb, se, ke = _lum(b["spec"]), _lum(b["key"]), _lum(e["spec"]), _lum(e["key"])
    bad = []
    for val in np.unique(keys[inside]):
        m = _erode(inside & (keys == val), 1)
        for img in (kb, ke):  # key light in shadow: no ratio
            v = img[m & (img > 0)]
            m = m & (img > 0.05 * (_p99(v) if v.size else 0.0))
        m &= (sb > 0) & (se > 0)
        n = int(m.sum())
        if n < REGION_PX:
            continue
        gb = min(float(np.median(np.log2(sb[m] / kb[m]))), GLOSS_CAP)
        ge = min(float(np.median(np.log2(se[m] / ke[m]))), GLOSS_CAP)
        label = name(m)
        res["regions"].append({"region": label, "px": n, "blender": round(gb, 3), "engine": round(ge, 3)})
        if abs(ge - gb) > GLOSS_LOG2:
            cause = "roughness not wired or too low?" if ge > gb else "roughness too high or metallic not wired?"
            bad.append(f"{label} ({n} px) highlight {2 ** ge:.1f}x the key light, Blender {2 ** gb:.1f}x "
                       f"(engine {'shinier' if ge > gb else 'duller'}: {cause})")
    if res["regions"]:
        res["result"], res["why"] = ("fail", "; ".join(bad)) if bad else ("pass", "")
    else:
        res["why"] = "no region lit by both lights"
    return res


def compare(engine, blender):
    """engine {light: img}, blender {light: img, '<grazing light>_flat': img, 'albedo': img, optional 'roughness' /
    'metallic' passes} -> report: normal (detail correlation per grazing light; h/v = the lower of the two), ratios
    (albedo-region brightness under the key light), gloss (highlight against the key light per region), result, why."""
    shape = np.asarray(blender["key"]).shape[:2]
    for k, v in list(engine.items()) + list(blender.items()):
        if np.asarray(v).shape[:2] != shape:
            why = f"image {k} is {np.asarray(v).shape[:2]}, expected {shape}"
            return {"normal": {"result": "fail", "why": why}, "ratios": {"result": "fail", "why": why},
                    "gloss": {"result": "fail", "why": why}, "result": "fail", "why": why}
    obj = (_lum(blender["albedo"]) > 1e-6) | (_lum(blender["key"]) > 1e-6)
    inside = _erode(obj, 2)
    n, r, g = _normal(engine, blender, inside), _ratios(engine, blender, inside), _gloss(engine, blender, inside)
    parts = [n["result"], r["result"], g["result"]]
    result = "fail" if "fail" in parts else ("pass" if "pass" in parts else "skipped")
    why = "; ".join(f"{name}: {x['why']}" for name, x in (("normal", n), ("ratios", r), ("gloss", g))
                    if x["result"] == "fail")
    return {"normal": n, "ratios": r, "gloss": g, "result": result, "why": why}
