"""numpy raster tools for bake/texture work: UV coverage, edge padding, compositing, image load/save.

Arrays follow Blender's pixel order: shape (height, width[, channels]), row 0 is the bottom row (v = 0)."""
import os

import numpy as np

import bpy


def _uv_tris(mesh, uv_layer=None):
    """UV triangles of the mesh, shape (n, 3, 2), from the loop triangulation."""
    layer = mesh.uv_layers.get(uv_layer) if uv_layer else mesh.uv_layers.active
    if layer is None:
        raise ValueError(f"mesh {mesh.name} has no UV layer {uv_layer or '(active)'}")
    mesh.calc_loop_triangles()
    n = len(mesh.loop_triangles)
    loops = np.empty(n * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("loops", loops)
    uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    layer.data.foreach_get("uv", uv)
    return uv.reshape(-1, 2)[loops].reshape(n, 3, 2)


def coverage(mesh, res, uv_layer=None, tile=0):
    """Bool mask (h, w): True where a pixel centre lies inside (or on the edge of) a UV triangle. Only triangles of
    UDIM tile `tile` (centroid u in [tile, tile + 1)) count, moved to 0..1."""
    w, h = res
    tris = _uv_tris(mesh, uv_layer).astype(np.float64)
    if len(tris):
        keep = np.floor(tris[:, :, 0].mean(axis=1)) == tile
        tris = tris[keep]
        tris[:, :, 0] -= tile
    return fill(tris * (w, h), w, h)


def fill(tris, w, h, out=None):
    """Bool mask (h, w): True where a pixel centre lies inside (or on the edge of) a triangle given in pixel units
    (n, 3, 2); pixel (x, y) has its centre at (x + 0.5, y + 0.5)."""
    out = np.zeros((h, w), dtype=bool) if out is None else out
    eps = 1e-7
    for p in tris:
        (x0, y0), (x1, y1), (x2, y2) = p
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        lo = np.maximum(np.floor(p.min(axis=0) - 0.5).astype(int), 0)
        hi = np.minimum(np.ceil(p.max(axis=0) - 0.5).astype(int), (w - 1, h - 1))
        if (hi < lo).any():
            continue
        ys, xs = np.mgrid[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
        cx, cy = xs + 0.5, ys + 0.5
        a = ((y1 - y2) * (cx - x2) + (x2 - x1) * (cy - y2)) / den
        b = ((y2 - y0) * (cx - x2) + (x0 - x2) * (cy - y2)) / den
        inside = (a >= -eps) & (b >= -eps) & (1.0 - a - b >= -eps)
        out[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1] |= inside
    return out


def dilate(img, mask, px):
    """Edge padding: grow the masked pixels px rings outward (8-neighbour average); masked pixels stay unchanged."""
    flat = img.ndim == 2
    out = (img[..., None] if flat else img).copy()
    m = mask.astype(bool).copy()
    h, w = m.shape
    offs = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]
    for _ in range(int(px)):
        pm = np.pad(m, 1)
        grown = np.zeros_like(m)
        for dy, dx in offs:  # whole-image work is boolean only; values are computed for the ring pixels
            grown |= pm[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
        ys, xs = np.nonzero(grown & ~m)
        if not len(ys):
            break
        acc = np.zeros((len(ys), out.shape[2]), dtype=np.float64)
        cnt = np.zeros(len(ys), dtype=np.int32)
        for dy, dx in offs:
            ny, nx = ys + dy, xs + dx
            ok = (ny >= 0) & (ny < h) & (nx >= 0) & (nx < w)
            ny, nx = np.clip(ny, 0, h - 1), np.clip(nx, 0, w - 1)
            ok &= m[ny, nx]
            acc += out[ny, nx] * ok[:, None]
            cnt += ok
        out[ys, xs] = (acc / cnt[:, None]).astype(out.dtype)
        m[ys, xs] = True
    return out[..., 0] if flat else out


def downsample(img, mask, f, normal=False):
    """Reduce (h*f, w*f) to (h, w): each block becomes the coverage-weighted mean of its covered pixels (island
    borders are not darkened by the background); the mask keeps blocks with any coverage. normal=True: values
    0..1 are vectors, averaged and renormalised."""
    flat = img.ndim == 2
    a = (img[..., None] if flat else img).astype(np.float64)
    H, W, c = a.shape
    h, w = H // f, W // f
    m = mask.astype(np.float64)[:h * f, :w * f].reshape(h, f, w, f)
    a = a[:h * f, :w * f]
    if normal:
        a = a * 2.0 - 1.0
    blocks = a.reshape(h, f, w, f, c)
    wsum = m.sum(axis=(1, 3))
    out = (blocks * m[..., None]).sum(axis=(1, 3)) / np.maximum(wsum, 1e-12)[..., None]
    if normal:
        ln = np.linalg.norm(out[..., :3], axis=-1, keepdims=True)
        out[..., :3] = np.where(ln > 1e-9, out[..., :3] / np.maximum(ln, 1e-9), (0.0, 0.0, 1.0))
        out = out * 0.5 + 0.5
    out = out.astype(np.float32)
    return (out[..., 0] if flat else out), wsum > 0


def composite(buffers, conflict_mask=False):
    """Combine (image, mask) buffers; the first buffer covering a pixel wins. Returns (image, mask, conflicts):
    conflicts = pixels covered twice with values differing by more than 1/255 (conflict_mask=True: also the
    boolean conflict mask as a fourth value)."""
    img0, _ = buffers[0]
    out = np.zeros_like(img0)
    taken = np.zeros(img0.shape[:2], dtype=bool)
    conflict = np.zeros_like(taken)
    for img, mask in buffers:
        mask = mask.astype(bool)
        both = taken & mask
        if both.any():
            diff = np.abs(out[both].astype(np.float64) - img[both].astype(np.float64))
            bad = diff.max(axis=-1) > 1.0 / 255.0 if diff.ndim > 1 else diff > 1.0 / 255.0
            ys, xs = np.nonzero(both)
            conflict[ys[bad], xs[bad]] = True
        fresh = mask & ~taken
        out[fresh] = img[fresh]
        taken |= mask
    if conflict_mask:
        return out, taken, int(conflict.sum()), conflict
    return out, taken, int(conflict.sum())


def _rgba(arr):
    a = np.asarray(arr, dtype=np.float32)
    if a.ndim == 3 and a.shape[-1] == 1:
        a = a[..., 0]
    if a.ndim == 2:
        a = np.repeat(a[..., None], 3, axis=-1)
    if a.shape[-1] == 3:
        a = np.concatenate([a, np.ones(a.shape[:2] + (1,), dtype=np.float32)], axis=-1)
    return np.ascontiguousarray(a)


def load(path):
    """Image file -> float32 (h, w, 4) without colour conversion (Non-Color)."""
    img = bpy.data.images.load(path, check_existing=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        return px.reshape(h, w, 4)
    finally:
        bpy.data.images.remove(img)


def to_srgb(lin):
    """Linear values (0..1) -> sRGB-encoded values (the IEC 61966-2-1 curve)."""
    lin = np.clip(lin, 0.0, 1.0)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1.0 / 2.4) - 0.055)


def save(path, arr, bits=8, srgb=False):
    """float array (h, w[, 3|4]) -> PNG with 8 or 16 bits per channel, no colour conversion (Non-Color);
    srgb=True encodes linear colour values for an sRGB image (alpha stays linear)."""
    if bits not in (8, 16):
        raise ValueError("bits must be 8 or 16")
    a = _rgba(arr)
    if srgb:
        a = a.copy()
        a[..., :3] = to_srgb(a[..., :3])
    h, w = a.shape[:2]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    img = bpy.data.images.new("~vbtmp~raster", w, h, alpha=True, float_buffer=bits == 16)
    try:
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(a.ravel())
        if bits == 8:
            img.filepath_raw = path
            img.file_format = "PNG"
            img.save()
        else:
            sc = bpy.context.scene
            st = sc.render.image_settings
            keep = (st.file_format, st.color_mode, st.color_depth, st.compression)
            st.file_format, st.color_mode, st.color_depth, st.compression = "PNG", "RGBA", "16", 15
            try:
                img.save_render(path, scene=sc)
            finally:
                st.file_format, st.color_mode, st.color_depth, st.compression = keep
    finally:
        bpy.data.images.remove(img)
    return path
