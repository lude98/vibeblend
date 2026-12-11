"""Texture compression table per map/quality/engine and a block-compression error estimate.

No bpy: loaded by path in tests and by hosts.py (which also runs in a plain Python without numpy: numpy is imported
inside the estimate functions only; the table functions are pure Python). The BC1/BC4 encoders are estimates (endpoint fit and palette
quantisation per 4x4 block), vectorised over blocks in numpy, not real encoders.
"""
import difflib

QUALITY = ("normal", "high")
MAPS = ("BaseColor", "Normal", "ORM", "Emissive", "Height")
ORM_LEVELS = 12        # 95th percentile error (8-bit levels) in G or B above which BC1 is too coarse for ORM
NORMAL_DEG = 4.0       # 95th percentile angle error (degrees) above which BC5 is reported

# Unreal TextureCompressionSettings per (map, quality). BaseColor with alpha stays TC_DEFAULT (Unreal picks
# DXT5/BC3 itself when the texture has an alpha channel) and TC_BC7 at "high" (BC7 stores alpha).
_UNREAL = {
    "BaseColor": ("TC_DEFAULT", "TC_BC7"),
    "Normal": ("TC_NORMALMAP", "TC_NORMALMAP"),
    "ORM": ("TC_MASKS", "TC_BC7"),
    "Emissive": ("TC_DEFAULT", "TC_BC7"),
    "Height": ("TC_GRAYSCALE", "TC_GRAYSCALE"),
}
# Godot compress/normal_map: 0 detect, 1 enable, 2 disabled. BaseColor, ORM, Emissive and Height are no normal maps,
# so they get 2 (disabled); Normal gets 1.
_GODOT_NORMAL_MAP = {"BaseColor": "2", "Normal": "1", "ORM": "2", "Emissive": "2", "Height": "2"}


def _check(map_name, quality):
    if map_name not in MAPS:
        raise ValueError("unknown map %r; one of %s" % (map_name, ", ".join(MAPS)))
    if quality not in QUALITY:
        raise ValueError("unknown quality %r; one of %s" % (quality, ", ".join(QUALITY)))


def resolve(compress):
    """Every map -> quality; defaults to "normal". Unknown map or quality raises ValueError with a suggestion."""
    out = {m: "normal" for m in MAPS}
    for m, q in (compress or {}).items():
        if m not in MAPS:
            near = difflib.get_close_matches(str(m), MAPS, n=1, cutoff=0.4)
            hint = " (did you mean %r?)" % near[0] if near else ""
            raise ValueError("unknown map %r%s; maps: %s" % (m, hint, ", ".join(MAPS)))
        if q not in QUALITY:
            raise ValueError("unknown quality %r for map %r; one of %s" % (q, m, ", ".join(QUALITY)))
        out[m] = q
    return out


def unreal(map, quality):
    """Unreal TextureCompressionSettings name."""
    _check(map, quality)
    return _UNREAL[map][QUALITY.index(quality)]


def godot(map, quality):
    """Godot .import parameters (name -> value as written in the file)."""
    _check(map, quality)
    return {"compress/mode": "2", "compress/normal_map": _GODOT_NORMAL_MAP[map],
            "compress/high_quality": "true" if quality == "high" else "false", "mipmaps/generate": "true"}


def job(compress, platform):
    """Resolved settings for the engine jobs."""
    q = resolve(compress)
    return {"unreal": {m: unreal(m, q[m]) for m in MAPS}, "godot": {m: godot(m, q[m]) for m in MAPS},
            "etc2_astc": platform == "mobile"}


def map_of(filename):
    """Map of an extracted texture file name (T_<Asset>_<Map>.png[.import]); None if it is none of MAPS."""
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if name.endswith(".import"):
        name = name[:-len(".import")]
    stem = name.rsplit(".", 1)[0] if "." in name else name
    for m in MAPS:
        if stem.endswith("_" + m):
            return m
    return None


def blocks(img, n=4096, seed=0):
    """Up to n random 4x4 blocks of img (h, w, c) as (k, 16, c); edge-padded to a multiple of 4, deterministic."""
    import numpy as np
    img = np.asarray(img)       # cast only the picked blocks below (a 4k RGBA float64 copy is ~512 MB)
    if img.ndim == 2:
        img = img[:, :, None]
    h, w, _ = img.shape
    bh, bw = -(-h // 4), -(-w // 4)
    count = bh * bw
    pick = np.random.default_rng(seed).choice(count, size=min(n, count), replace=False)
    # Clipped indices equal edge padding without copying a padded image (4096 x 4096 stays cheap).
    rows = np.minimum((pick // bw)[:, None] * 4 + np.arange(4), h - 1)
    cols = np.minimum((pick % bw)[:, None] * 4 + np.arange(4), w - 1)
    out = img[rows[:, :, None], cols[:, None, :]].astype(float)
    return out.reshape(len(pick), 16, img.shape[2])


def bc1(blocks):
    """BC1 estimate: principal axis per block, min/max projection as 5:6:5 endpoints with floor/ceil refinement
    (each endpoint channel rounded down or up, best of 2^6 kept), 4-entry palette."""
    import numpy as np
    b = np.asarray(blocks, dtype=float)
    mean = b.mean(axis=1, keepdims=True)
    axis = np.linalg.svd(b - mean, full_matrices=False)[2][:, 0, :]
    t = np.einsum("kpc,kc->kp", b - mean, axis)
    scale = np.array([31.0, 63.0, 31.0])
    raw = [np.clip(mean[:, 0, :] + tt[:, None] * axis, 0.0, 1.0) * scale for tt in (t.min(axis=1), t.max(axis=1))]
    # Like a real encoder, try rounding every endpoint channel down or up (2^6 combinations) and keep the best:
    # the interpolated palette entries then resolve finer than the 5-bit step.
    up = (np.arange(64)[:, None] >> np.arange(6)) & 1                                 # (64, 6)
    out = np.empty_like(b)
    for s in range(0, len(b), 128):
        sl = slice(s, s + 128)
        lo = [np.floor(r[sl]) for r in raw]
        c0 = np.clip(lo[0][:, None, :] + up[None, :, :3], 0, scale) / scale           # (k, 64, 3)
        c1 = np.clip(lo[1][:, None, :] + up[None, :, 3:], 0, scale) / scale
        pal = np.stack([c0, c1, (2 * c0 + c1) / 3, (c0 + 2 * c1) / 3], axis=2)         # (k, 64, 4, 3)
        d = ((b[sl][:, None, :, None, :] - pal[:, :, None, :, :]) ** 2).sum(-1)       # (k, 64, 16, 4)
        idx = d.argmin(-1)                                                             # (k, 64, 16)
        best = np.take_along_axis(d, idx[..., None], axis=3)[..., 0].sum(-1).argmin(1)  # (k,)
        rows = np.arange(len(best))
        out[sl] = np.take_along_axis(pal[rows, best], idx[rows, best][:, :, None], axis=1)
    return out


def bc4(blocks):
    """BC4 estimate: 8-bit min/max endpoints, 8 evenly spaced levels, nearest level."""
    import numpy as np
    b = np.asarray(blocks, dtype=float)
    lo = np.round(b.min(axis=1, keepdims=True) * 255) / 255
    hi = np.round(b.max(axis=1, keepdims=True) * 255) / 255
    pal = lo[:, :, None] + (hi - lo)[:, :, None] * (np.arange(8) / 7.0)               # (k, 1, 8)
    idx = np.abs(b[:, :, None] - pal).argmin(-1)
    return np.take_along_axis(np.broadcast_to(pal, (len(b), 16, 8)), idx[:, :, None], axis=2)[:, :, 0]


def _rgb(img):
    import numpy as np
    img = np.asarray(img)
    if img.ndim != 3 or img.shape[2] < 3:
        raise ValueError("expected an image with at least 3 channels (h, w, c), got shape %s" % (img.shape,))
    return img[:, :, :3]


def orm_error(img, n=4096, seed=0):
    """(G, B) 95th percentile BC1 error in 8-bit levels on sampled blocks of an ORM image in 0..1.

    Only meaningful when ORM is at quality "normal" (BC1); callers skip it at "high" (BC7).
    """
    import numpy as np
    b = blocks(_rgb(img), n, seed)
    err = np.abs(bc1(b) - b) * 255.0
    return float(np.percentile(err[:, :, 1], 95)), float(np.percentile(err[:, :, 2], 95))


def normal_error(img, n=4096, seed=0):
    """95th percentile angle (degrees) between the original unit normals and BC5 (two BC4 channels, z rebuilt).

    The stored normal is normalised first (normal maps hold unit vectors), then x and y are compressed.
    """
    import numpy as np
    v = blocks(_rgb(img), n, seed) * 2.0 - 1.0
    v = v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)
    xy = (v[:, :, :2] + 1.0) * 0.5
    x = bc4(xy[:, :, 0]) * 2.0 - 1.0
    y = bc4(xy[:, :, 1]) * 2.0 - 1.0
    z = np.sqrt(np.maximum(0.0, 1.0 - x * x - y * y))
    r = np.stack([x, y, z], -1)
    r = r / np.maximum(np.linalg.norm(r, axis=-1, keepdims=True), 1e-9)
    ang = np.degrees(np.arccos(np.clip((r * v).sum(-1), -1.0, 1.0)))
    return float(np.percentile(ang, 95))
