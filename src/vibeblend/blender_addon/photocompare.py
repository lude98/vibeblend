"""vb.photo_compare: a render of the scene from a camera against a reference photo, as numbers.

Silhouette IoU, centre drift, aspect, width per horizontal band and colour statistics, at most 5 answer lines.
The photo mask is its alpha channel (cut-out) or everything that differs from the border colour (flood fill).
"""
import math
import os
import tempfile

import bpy

try:
    import numpy as np
except Exception:  # pragma: no cover - the add-on needs numpy for this tool only
    np = None

from . import capture

MAX_SIDE = 512
BG_DIST = 0.08          # linear-RGB distance to the median border colour that still counts as background
MIN_BG = 0.02           # less background than this: nothing to separate
MIN_BORDER_BG = 0.5     # less of the border than this is background: the subject fills the frame
_FILLS = "photo has no background to separate (the subject fills the frame) -> use a cut-out PNG with alpha"
ALPHA_SHARE = 0.01      # more transparent pixels than this: use the alpha channel
BAND_TOL = 0.05
RATIO_LO, RATIO_HI = 0.85, 1.18
DETAIL_FLOOR = 0.005    # mean |lum - 3x3 blur| below this on both sides is render noise on a smooth surface, no
                        # texture (a plain cube: 0.001-0.002; the ratio of two such values says nothing)
_W709 = (0.2126, 0.7152, 0.0722)


def _srgb(a):
    a = np.clip(a, 0.0, 1.0)
    return np.where(a <= 0.0031308, a * 12.92, 1.055 * np.power(a, 1 / 2.4) - 0.055)


def _lin(a):
    return np.where(a <= 0.04045, a / 12.92, np.power((a + 0.055) / 1.055, 2.4))


def _load(path):
    """-> float32 array (h, w, 4), top row first, RGB display-referred (sRGB 0..1), alpha straight."""
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = img.size
        if w < 1 or h < 1:  # Blender loads a non-image as an empty image
            raise ValueError(path)
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        flt = bool(img.is_float)
    finally:
        bpy.data.images.remove(img)
    a = px.reshape(h, w, 4)[::-1].copy()
    if flt:  # float files (EXR, HDR) hold scene-linear values
        a[..., :3] = _srgb(a[..., :3])
    return a


def _downscale(a):
    h, w = a.shape[:2]
    f = max(1, -(-max(h, w) // MAX_SIDE))
    if f == 1:
        return a
    h2, w2 = h // f, w // f
    return a[:h2 * f, :w2 * f].reshape(h2, f, w2, f, a.shape[2]).mean(axis=(1, 3))


def _background(rgb):
    """Pixels connected to the border whose linear colour is near the median border colour."""
    lin = _lin(rgb)
    h, w = lin.shape[:2]
    border = np.concatenate([lin[0], lin[-1], lin[:, 0], lin[:, -1]])
    ref = np.median(border, axis=0)
    dist = np.sqrt(((lin - ref) ** 2).sum(axis=2))
    cand = dist < BG_DIST
    seed = np.zeros((h, w), bool)
    seed[0], seed[-1], seed[:, 0], seed[:, -1] = True, True, True, True
    bg = seed & cand
    for _ in range(h + w):
        grown = bg.copy()
        grown[1:] |= bg[:-1]
        grown[:-1] |= bg[1:]
        grown[:, 1:] |= bg[:, :-1]
        grown[:, :-1] |= bg[:, 1:]
        grown &= cand
        if (grown == bg).all():
            break
        bg = grown
    # anti-aliased edge pixels sit between background and subject: take the half-covered ones into the subject
    fg = ~bg
    near = fg.copy()
    near[1:] |= fg[:-1]
    near[:-1] |= fg[1:]
    near[:, 1:] |= fg[:, :-1]
    near[:, :-1] |= fg[:, 1:]
    return bg & ~(near & (dist >= BG_DIST / 2))


def photo_mask(a):
    """-> (mask, kind) or (None, error line)."""
    alpha = a[..., 3]
    if float((alpha < 0.5).mean()) > ALPHA_SHARE:
        m = alpha >= 0.5
        if not m.any():
            return None, "photo is fully transparent -> use a cut-out PNG with the subject opaque"
        return m, "alpha"
    bg = _background(a[..., :3])
    m = ~bg
    if float(bg.mean()) < MIN_BG or _border_share(bg) < MIN_BORDER_BG or _borders(m) == 4:
        return None, _FILLS
    if int(m.sum()) < max(4, m.size // 1000):
        return None, "photo has no subject to separate -> use a photo or cut-out PNG that shows the model"
    return m, "background"


def _borders(m):
    """How many image borders the mask touches (0-4)."""
    return int(m[0].any()) + int(m[-1].any()) + int(m[:, 0].any()) + int(m[:, -1].any())


def _border_share(m):
    """Share of the image's border pixels inside the mask."""
    return float(np.concatenate([m[0], m[-1], m[:, 0], m[:, -1]]).mean())


def _render_mask(sc, cam, objs, w, h, tmp):
    """Silhouette of objs from cam at w x h: Cycles, 1 sample, transparent film. Restores every setting."""
    r = sc.render
    imf = r.image_settings
    saved = [(r, "engine", r.engine), (r, "resolution_x", r.resolution_x), (r, "resolution_y", r.resolution_y),
             (r, "resolution_percentage", r.resolution_percentage), (r, "film_transparent", r.film_transparent),
             (r, "filepath", r.filepath), (sc, "camera", sc.camera), (imf, "file_format", imf.file_format),
             (imf, "color_mode", imf.color_mode)]
    if hasattr(imf, "media_type"):
        saved.insert(0, (imf, "media_type", imf.media_type))
    for k in ("samples", "use_denoising"):
        if hasattr(sc.cycles, k):
            saved.append((sc.cycles, k, getattr(sc.cycles, k)))
    hidden = capture._isolate(sc, objs)
    try:
        sc.camera = cam
        r.engine = "CYCLES"
        sc.cycles.samples = 1
        if hasattr(sc.cycles, "use_denoising"):
            sc.cycles.use_denoising = False
        r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100
        r.film_transparent = True
        if hasattr(imf, "media_type"):
            imf.media_type = "IMAGE"
        imf.file_format = "PNG"
        imf.color_mode = "RGBA"
        r.filepath = tmp
        bpy.ops.render.render(write_still=True)
    finally:
        capture._unisolate(hidden)
        for o, k, v in reversed(saved):
            try:
                setattr(o, k, v)
            except Exception:
                pass
    return _load(tmp)[..., 3] >= 0.5


def _render_colour(sc, cam, objs, w, h, tmp):
    """Render with the scene engine and lights at w x h (capture._render_view keeps the scene aspect, so it is set
    to the photo's). Workbench ignores roughness, bump and lights: a Workbench scene renders with Cycles here."""
    r = sc.render
    saved = (r.resolution_x, r.resolution_y, sc.camera, r.engine)
    try:
        sc.camera = cam
        r.resolution_x, r.resolution_y = w, h
        if r.engine == "BLENDER_WORKBENCH":
            r.engine = "CYCLES"
        capture._render_view("camera", w, h, "render", tmp, objs, only=True)
    finally:
        r.resolution_x, r.resolution_y, sc.camera, r.engine = saved
    return _load(tmp)[..., :3]


def _bbox(m):
    ys, xs = np.nonzero(m)
    return int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())


def _centroid(m):
    ys, xs = np.nonzero(m)
    return float(xs.mean()), float(ys.mean())


def _bands(a, b, n):
    """Mean row width of masks a (ours) and b (photo) in n equal slices of the union bbox height."""
    y0 = min(_bbox(a)[2], _bbox(b)[2])
    y1 = max(_bbox(a)[3], _bbox(b)[3]) + 1
    edges = np.linspace(y0, y1, n + 1).round().astype(int)
    out = []
    for k in range(n):
        lo, hi = int(edges[k]), max(int(edges[k + 1]), int(edges[k]) + 1)
        wa = float(a[lo:hi].sum()) / (hi - lo)
        wb = float(b[lo:hi].sum()) / (hi - lo)
        out.append(wa / wb if wb > 0 else None)
    return out


def _blur3(x):
    p = np.pad(x, 1, mode="edge")
    h, w = x.shape
    return sum(p[i:i + h, j:j + w] for i in range(3) for j in range(3)) / 9.0


def colour_stats(rgb, m):
    """lum, sat, warm, highlights, detail, spread over the mask (sRGB 0..1)."""
    lum = rgb @ np.array(_W709, dtype=np.float32)
    v = rgb.max(axis=2)
    s = np.where(v > 1e-6, (v - rgb.min(axis=2)) / np.maximum(v, 1e-6), 0.0)
    ll = lum[m]
    return {
        "lum": float(ll.mean()), "sat": float(s[m].mean()),
        "warm": float((rgb[..., 0] - rgb[..., 2])[m].mean()),
        "highlights": float((v[m] > 0.9).mean()),
        "detail": float(np.abs(lum - _blur3(lum))[m].mean()),
        "spread": float(np.percentile(ll, 90) - np.percentile(ll, 10)),
    }


def _ratio(a, b):
    return a / b if b > 1e-6 else None


def _fmt(r):
    return "-" if r is None else f"{r:.2f}"


_COLOUR_HINTS = {
    "sat": ("less saturated", "more saturated", "raise colour saturation / use richer base colours",
            "desaturate the base colours"),
    "highlights": ("fewer highlights", "more highlights", "lower roughness or add a stronger key light",
                   "raise roughness or soften the light"),
    "detail": ("less fine detail", "more fine detail", "add bump / roughness variation or surface noise",
               "calm the surface texture or bump strength"),
    "spread": ("flatter tone range", "wider tone range", "add contrast (light direction, darker shadows)",
               "reduce contrast (fill light, softer shadows)"),
}


def _save_png(rgb, path):
    h, w = rgb.shape[:2]
    out = np.ones((h, w, 4), np.float32)
    out[..., :3] = np.clip(rgb, 0, 1)
    img = bpy.data.images.new(".vb_photo_cmp", w, h, alpha=False)
    try:
        img.pixels.foreach_set(out[::-1].ravel())
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


def _edge(m):
    p = np.pad(m, 1, mode="constant")
    inner = p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    return m & ~inner


def _names(objs, target):
    if objs is None:
        return "scene"
    names = [o.name for o in objs]
    return ",".join(names[:3]) + (f"+{len(names) - 3}" if len(names) > 3 else "")


def compare(image, target=None, camera=None, bands=5, out=None):
    sc = bpy.context.scene
    cam = camera if isinstance(camera, bpy.types.Object) else (bpy.data.objects.get(camera) if camera else sc.camera)
    if camera and cam is None:
        return f"no camera '{camera}'"
    if cam is None:
        return ("photo_compare needs a camera matching the photo -> vb.camera(loc, target, lens) "
                "(same lens and angle as the photo)")
    if cam.type != "CAMERA":
        return (f"photo_compare: '{cam.name}' is not a camera -> camera='<camera name>' or vb.camera(loc, target, "
                "lens) matching the photo")
    path = bpy.path.abspath(str(image))
    if not os.path.isfile(path):
        return f"photo missing: {image}"
    try:
        objs = capture.resolve_targets(target)
    except ValueError:
        return f"no object matches '{target}'"
    objs = capture.visible_geometry(sc, objs)
    if not objs:
        return f"no object matches '{target}'" if target else "photo_compare: no visible geometry in the scene"
    if np is None:
        return "photo_compare needs numpy (missing in this Blender build)"
    bands = max(1, min(int(bands), 12))

    try:
        photo = _downscale(_load(path))
    except (RuntimeError, ValueError, OSError):
        return f"photo unreadable: {image}"
    h, w = photo.shape[:2]
    pm, kind = photo_mask(photo)
    if pm is None:
        return kind
    out = out or os.path.join(tempfile.gettempdir(), "vibeblend", "photo_compare")
    os.makedirs(out, exist_ok=True)
    stem = os.path.splitext(os.path.basename(path))[0]
    tmp_a = os.path.join(out, f"{stem}_ours_mask.png")
    tmp_c = os.path.join(out, f"{stem}_ours_colour.jpg")
    try:
        om = _render_mask(sc, cam, objs, w, h, tmp_a)
        if not om.any():
            return f"photo_compare: {_names(objs, target)} not visible from camera {cam.name} -> vb.frame() shows what the camera sees"
        if kind == "background" and _border_share(om) > 1 - MIN_BORDER_BG:
            # the camera matches the photo, so the photo's subject covers most of its border too: the border colour
            # is the subject's, and the "subject" found is a scrap of real background at an edge
            return _FILLS
        colour = _render_colour(sc, cam, objs, w, h, tmp_c)
    finally:
        for p in (tmp_a, tmp_c):
            try:
                os.remove(p)
            except OSError:
                pass
    if colour.shape[:2] != (h, w):
        colour = _downscale(colour)[:h, :w]

    inter = float((om & pm).sum())
    union = float((om | pm).sum())
    (ox, oy), (px_, py_) = _centroid(om), _centroid(pm)
    ob, pb = _bbox(om), _bbox(pm)
    oar = (ob[1] - ob[0] + 1) / (ob[3] - ob[2] + 1)
    par = (pb[1] - pb[0] + 1) / (pb[3] - pb[2] + 1)
    ratios = _bands(om, pm, bands)
    so, sp = colour_stats(colour, om), colour_stats(photo[..., :3], pm)

    cam_name = cam.name
    lines = [f"photo_compare {_names(objs, target)} vs {os.path.basename(path)} ({w}x{h}, camera {cam_name}): "
             f"IoU {inter / union:.2f} | centre {ox - px_:+.0f},{oy - py_:+.0f} px | aspect {oar / par:.2f}x | mask {kind}",
             "width by band (top->bottom, ours/photo): " + " ".join(_fmt(r) for r in ratios)]
    cr = {k: _ratio(so[k], sp[k]) for k in ("lum", "sat", "highlights", "detail", "spread")}
    lines.append(
        f"colour (ours/photo): lum {_fmt(cr['lum'])}x (alarm only: photo light) | sat {_fmt(cr['sat'])}x | "
        f"warm {so['warm'] - sp['warm']:+.2f} | highlights {_fmt(cr['highlights'])}x | detail {_fmt(cr['detail'])}x | "
        f"spread {_fmt(cr['spread'])}x")

    hints = []
    for k, r in enumerate(ratios, 1):
        if r is not None and abs(r - 1) > BAND_TOL:
            hints.append(f"band {k} {'wider' if r > 1 else 'narrower'} by {round(abs(r - 1) * 100)}% -> correct half of it; "
                         "perspective gaps are expected, at most 2 reshaping rounds")
    for k, (lo_txt, hi_txt, lo_fix, hi_fix) in _COLOUR_HINTS.items():
        r = cr[k]
        if k == "detail" and max(so[k], sp[k]) < DETAIL_FLOOR:
            continue
        if r is not None and not RATIO_LO <= r <= RATIO_HI:
            hints.append(f"{k} {r:.2f}x: ours {'lower' if r < 1 else 'higher'} than the photo -> {lo_fix if r < 1 else hi_fix}")
    if hints:
        lines.append("hints: " + " ; ".join(hints[:3]))

    base = os.path.join(out, stem)
    dark = np.clip(photo[..., :3] * 0.5, 0, 1)
    dark[_edge(pm)] = (0.0, 1.0, 0.0)
    dark[_edge(om)] = (1.0, 0.0, 0.0)
    ov, sd = base + "_overlay.png", base + "_side.png"
    _save_png(dark, ov)
    _save_png(np.concatenate([photo[..., :3], colour], axis=1), sd)
    lines.append(f"files: overlay={ov} side={sd}")
    return "\n".join(lines)
