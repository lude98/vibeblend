"""Channel passes for engine_verify (spec 17 'channels'; numpy, no bpy).

The engine renders the asset with a substitute unlit material that reads the imported textures and tangents and
outputs one channel per pass; Blender renders the same passes from the working maps (emission, Cycles). Passes:
'one' (constant 1: coverage and the engine's exposure scale), 'basecolor' (linear RGB), 'normal' (world normal as
n * 0.5 + 0.5 in the engine's own axes), 'roughness', 'metallic', 'ao' (ORM G, B, R). Blender adds 'normal_flat'
(the shading normal without the normal map): where the map adds detail, the engine's detail must point the same
way (a flipped green channel or a lost normal map shows as low correlation or missing amplitude).
Only interior pixels count (both silhouettes eroded, geometric edges left out); the silhouette is checked on its own.
A pass that fails names the Blender channel it resembles most (swapped ORM channels, BaseColor read as linear)."""
import numpy as np

PASSES = ("one", "basecolor", "normal", "roughness", "metallic", "ao")
SCALARS = ("roughness", "metallic", "ao")
MIN_PX = 50
ERODE_PX = 3
EDGE_DEG, EDGE_PX = 10.0, 2      # a shading-normal change > 10 deg between neighbours is a geometric edge (+- 2 px)
SIL_PX, SIL_SHARE = 2, 0.005     # silhouette: pixels > 2 px from the other mask, up to 0.5 % of the asset
TOL = {"basecolor": (0.04, 0.12), "roughness": (0.05, 0.15), "metallic": (0.05, 0.15), "ao": (0.05, 0.15)}
NORMAL_DEG = (6.0, 20.0)         # median / 90 % angle between the world normals
DETAIL_DEG = 3.0                 # pixels the normal map tilts by more than this carry detail
MIN_CORR, AMP = 0.5, (0.5, 2.0)
AXIS_SHARE = 0.1                 # an axis with >= 10 % of the detail is judged on its own (a flipped green channel
                                 # mirrors only the detail along the texture's V; mostly-horizontal detail hides it)
# world axes of the engines in Blender coordinates: blender = engine[idx] * sign
AXES = {"unreal": ((0, 1, 2), (1.0, -1.0, 1.0)), "godot": ((0, 2, 1), (1.0, -1.0, 1.0)),
        "blender": ((0, 1, 2), (1.0, 1.0, 1.0))}


def _shift(m, dy, dx):
    out = np.zeros_like(m)
    h, w = m.shape
    out[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)] = m[max(-dy, 0):h + min(-dy, 0),
                                                                    max(-dx, 0):w + min(-dx, 0)]
    return out


def dilate(m, r):
    out = m.copy()
    for _ in range(r):
        out = out | _shift(out, 1, 0) | _shift(out, -1, 0) | _shift(out, 0, 1) | _shift(out, 0, -1)
    return out


def erode(m, r):
    return ~dilate(~m, r)


def srgb_encode(x):
    x = np.clip(x, 0.0, None)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def decode_normal(img, engine="blender"):
    """World normals in Blender axes from an n * 0.5 + 0.5 image in the engine's axes."""
    idx, sign = AXES[engine]
    n = img[..., :3].astype(np.float64) * 2.0 - 1.0
    n = n[..., list(idx)] * np.array(sign)
    ln = np.linalg.norm(n, axis=-1, keepdims=True)
    return n / np.maximum(ln, 1e-9)


def _angle(a, b):
    return np.degrees(np.arccos(np.clip((a * b).sum(-1), -1.0, 1.0)))


def edges(flat_n, mask):
    """Geometric edges from the shading normals (Blender's normal_flat pass), widened by EDGE_PX."""
    e = np.zeros(mask.shape, bool)
    for dy, dx in ((0, 1), (1, 0)):
        nb = np.roll(flat_n, (-dy, -dx), axis=(0, 1))
        e |= _angle(flat_n, nb) > EDGE_DEG
    return dilate(e & mask, EDGE_PX)


def _stats(err):
    return float(np.median(err)), float(np.percentile(err, 90))


def _scalar(img):
    return img[..., :3].mean(-1) if img.ndim == 3 else img


def compare(e, b, engine):
    """e: engine passes {pass: (h, w, c) linear}; b: Blender passes (+ 'normal_flat'). Returns {result, why,
    silhouette, channels: {pass: {result, median, p90, ...}}}; result 'skipped' when too few interior pixels."""
    out = {"result": "pass", "why": "", "silhouette": {}, "channels": {}}
    b_one, e_one = _scalar(b["one"]), _scalar(e["one"])
    b_mask = b_one > 0.5
    lit = e_one[e_one > 1e-4]
    if b_mask.sum() < MIN_PX or lit.size < MIN_PX:
        out.update(result="skipped" if b_mask.sum() < MIN_PX else "fail",
                   why="asset too small in the view" if b_mask.sum() < MIN_PX else "engine image empty")
        return out
    scale = float(np.percentile(lit, 90))  # the engine's exposure for a constant 1
    e_mask = e_one > 0.5 * scale
    miss = b_mask & ~dilate(e_mask, SIL_PX)
    extra = e_mask & ~dilate(b_mask, SIL_PX)
    n_off = int(miss.sum() + extra.sum())
    sil_ok = n_off <= max(20, SIL_SHARE * b_mask.sum())
    out["silhouette"] = {"result": "pass" if sil_ok else "fail", "missing_px": int(miss.sum()),
                         "extra_px": int(extra.sum()), "scale": round(scale, 4)}
    whys = [] if sil_ok else [f"silhouette off by {n_off} px (missing {int(miss.sum())}, extra {int(extra.sum())})"]
    flat = decode_normal(b["normal_flat"]) if "normal_flat" in b else None
    inner = erode(b_mask, ERODE_PX) & erode(e_mask, ERODE_PX)
    if flat is not None:
        inner &= ~edges(flat, b_mask)
    if inner.sum() < MIN_PX:
        out.update(result="skipped" if sil_ok else "fail", why="; ".join(whys) or "too few interior pixels")
        return out
    for p in PASSES[1:]:
        if p not in b or p not in e:
            continue
        if p == "normal":
            r = _normal(e[p] / scale, b[p], flat, inner, engine)
        else:
            r = _value(p, e[p] / scale, b, inner)
        out["channels"][p] = r
        if r["result"] == "fail":
            whys.append(r["why"])
    out["result"] = "fail" if whys else "pass"
    out["why"] = "; ".join(whys)
    return out


def _value(p, ev, b, inner):
    """BaseColor (RGB, compared sRGB-encoded) or one ORM channel against Blender's pass of the same name."""
    tol = TOL[p]
    if p == "basecolor":
        diff = lambda x: np.abs(srgb_encode(ev[..., :3]) - srgb_encode(x[..., :3])).max(-1)[inner]  # noqa: E731
    else:
        diff = lambda x: np.abs(_scalar(ev) - _scalar(x))[inner]  # noqa: E731
    med, p90 = _stats(diff(b[p]))
    r = {"result": "pass" if med <= tol[0] and p90 <= tol[1] else "fail", "median": round(med, 4),
         "p90": round(p90, 4)}
    if r["result"] == "fail":
        hint = ""
        if p == "basecolor":  # sRGB off: the engine shows the encoded values as linear
            if _stats(np.abs(ev[..., :3] - srgb_encode(b[p][..., :3])).max(-1)[inner])[0] <= tol[0]:
                hint = " (read as linear: sRGB off?)"
        else:
            near = {q: _stats(diff(b[q]))[0] for q in SCALARS if q != p and q in b}
            q = min(near, key=near.get) if near else None
            if q is not None and near[q] <= tol[0]:
                hint = f" (looks like {q}: ORM channels swapped?)"
        r["why"] = f"{p} off by {med:.2f} (median), {p90:.2f} (90 %){hint}"
    return r


def _normal(eimg, bimg, flat, inner, engine):
    ne, nb = decode_normal(eimg, engine), decode_normal(bimg)
    med, p90 = _stats(_angle(ne, nb)[inner])
    r = {"result": "pass", "median_deg": round(med, 2), "p90_deg": round(p90, 2)}
    whys = []
    if med > NORMAL_DEG[0] or p90 > NORMAL_DEG[1]:
        whys.append(f"world normal off by {med:.1f} deg (median), {p90:.1f} deg (90 %)")
    if flat is not None:
        det = inner & (_angle(nb, flat) > DETAIL_DEG)
        r["detail_px"] = int(det.sum())
        if det.sum() >= MIN_PX:
            db, de = (nb - flat)[det], (ne - flat)[det]
            sb, se = float((db * db).sum()), float((de * de).sum())
            corr = float((db * de).sum()) / max(np.sqrt(sb * se), 1e-12)
            amp = float(np.sqrt(se / max(sb, 1e-12)))
            for k in range(3):  # the worst axis that carries a share of the detail
                sbk, sek = float((db[:, k] ** 2).sum()), float((de[:, k] ** 2).sum())
                if sbk >= AXIS_SHARE * sb:
                    corr = min(corr, float((db[:, k] * de[:, k]).sum()) / max(np.sqrt(sbk * sek), 1e-12))
            r.update(corr=round(corr, 3), amp=round(amp, 3))
            if corr < MIN_CORR:
                whys.append(f"normal-map detail {'mirrored' if corr < 0 else 'lost'} (corr {corr:.2f}"
                            f"{': green channel flipped?' if corr < 0 else ''})")
            elif not AMP[0] <= amp <= AMP[1]:
                whys.append(f"normal-map detail {amp:.2f}x as strong as in Blender")
    if whys:
        r["result"] = "fail"
        r["why"] = "; ".join(whys)
    return r
