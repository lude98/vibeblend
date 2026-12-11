"""Procedural texture layers in UV space (spec 11, stage 4), numpy only: the texture job of the worker and the tests
run it without a scene.

rasterize() finds for every pixel centre the UV triangle that covers it and its barycentric weights; per-corner
attributes (rest position P, normal N, MikkTSpace tangent T and its sign S) are interpolated from them, per-face ones
(preset index, part index) copied. generate() evaluates the presets (materials.py) on the covered texels, tile by
tile: base colour with variation over three scales and wood grain, roughness over three scales, edge wear along the
mesh's own convex edges and corners (Edges: distances in metres, so the wear's width does not depend on the bake)
and the curvature bake's, dirt from AO, inside corners and the height above the floor, dust on up-facing surfaces,
smudges, rust, clustered scratches, emission (covered where those layers lie), and a detail height. The detail height
becomes a tangent-space normal from its slopes over the UV grid (one-sided at island borders) and is blended over
the baked normal map (RNM); with the baked relief it also forms the height map. Noise is 3D over the rest position,
so patterns run on across UV seams; octaves finer than a quarter of the texel density are left out (they would
alias).

Arrays follow raster.py: (height, width[, channels]), row 0 is v = 0. Normal maps are OpenGL (+green = +v)."""
import ast
import difflib
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

VERSION = 8            # part of the texture step's input key: raise it when the pixels change
CHUNK = 1 << 19        # points per interpolation chunk
NOISE_CHUNK = 1 << 14  # points per noise chunk: small enough to stay in cache (2-3 times faster than large ones)
TILE = 128             # rows per generate() tile
THREADS = min(4, os.cpu_count() or 1)
NYQUIST = 0.25         # finest pattern frequency, in cycles per texel
FLAT = (0.5, 0.5, 1.0)

_GRAD = np.array([[1, 1, 0], [-1, 1, 0], [1, -1, 0], [-1, -1, 0], [1, 0, 1], [-1, 0, 1], [1, 0, -1], [-1, 0, -1],
                  [0, 1, 1], [0, -1, 1], [0, 1, -1], [0, -1, -1], [1, 1, 0], [-1, 1, 0], [0, -1, 1], [0, -1, -1]],
                 dtype=np.float32)
_GX, _GY, _GZ = (np.ascontiguousarray(_GRAD[:, i]) for i in range(3))
PERIOD = 4096          # lattice cells before the noise repeats: 13 m at the finest octave of 1233 texels per metre


def _mix64(i):
    """splitmix64 finaliser: well-spread 64-bit values from integers."""
    with np.errstate(over="ignore"):
        h = (np.asarray(i, dtype=np.uint64) + np.uint64(0x9E3779B97F4A7C15)) * np.uint64(0xBF58476D1CE4E5B9)
        h ^= h >> np.uint64(31)
        h *= np.uint64(0x94D049BB133111EB)
        h ^= h >> np.uint64(29)
    return h


_PERM = np.argsort(_mix64(np.arange(PERIOD)), kind="stable").astype(np.int32)
_PERM2 = np.concatenate([_PERM, _PERM])  # sums of two table values and a coordinate stay in range without a modulo


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _lerp(a, b, t):
    return a + (b - a) * t


def _noise_chunk(p, seed):
    """Perlin gradient noise (float32): lattice corners hashed through a permutation table, the seed shifts the
    lattice; trilinear blend of the corner gradients with the quintic fade."""
    fl = np.floor(p)
    f = (p - fl).astype(np.float32)
    i = fl.astype(np.int32)
    h = int(_mix64(np.array([seed & 0xFFFFFFFF]))[0])
    m = PERIOD - 1
    x0 = (i[:, 0] + (h & m)) & m
    y0 = (i[:, 1] + ((h >> 12) & m)) & m
    z0 = (i[:, 2] + ((h >> 24) & m)) & m
    fx, fy, fz = f[:, 0], f[:, 1], f[:, 2]
    fz1 = fz - 1.0
    u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0)
    ux, uy, uz = u[:, 0], u[:, 1], u[:, 2]
    w = []
    for dx, gx in ((0, fx), (1, fx - 1.0)):
        a = _PERM2[x0 + dx]
        v = []
        for dy, gy in ((0, fy), (1, fy - 1.0)):
            axy = _PERM2[a + y0 + dy] + z0
            g0, g1 = _PERM2[axy] & 15, _PERM2[axy + 1] & 15
            v0 = gx * _GX[g0] + gy * _GY[g0] + fz * _GZ[g0]
            v0 += (gx * _GX[g1] + gy * _GY[g1] + fz1 * _GZ[g1] - v0) * uz
            v.append(v0)
        w.append(v[0] + (v[1] - v[0]) * uy)
    return w[0] + (w[1] - w[0]) * ux


def noise3(p, seed=0):
    """Gradient noise at points p (..., 3): float32 within -1..1, zero at lattice points, smooth (C2)."""
    p = np.asarray(p, dtype=np.float64)
    flat = p.reshape(-1, 3)
    out = np.empty(len(flat), dtype=np.float32)
    for s in range(0, len(flat), NOISE_CHUNK):
        out[s:s + NOISE_CHUNK] = np.clip(_noise_chunk(flat[s:s + NOISE_CHUNK], seed), -1.0, 1.0)
    return out.reshape(p.shape[:-1])


def fbm(p, freq, octaves=4, seed=0, nyquist=None, gain=0.5):
    """Octaves of noise3 at freq, 2 freq, ... cycles per unit of p, amplitudes 1, gain, ...; octaves above nyquist
    (cycles per unit) are left out, the sum is divided by the amplitudes of all octaves: within -1..1."""
    p = np.asarray(p, dtype=np.float64)
    flat = p.reshape(-1, 3)
    out = np.zeros(len(flat), dtype=np.float32)
    total, amp, f, octs = 0.0, 1.0, float(freq), []
    for o in range(octaves):
        if nyquist is None or f <= nyquist:
            octs.append((np.float32(amp), f, seed * 131 + o))
        total += amp
        amp *= gain
        f *= 2.0
    for s in range(0, len(flat), NOISE_CHUNK):  # chunk by chunk, all octaves: the points stay in cache
        c = flat[s:s + NOISE_CHUNK]
        acc = out[s:s + NOISE_CHUNK]
        for a, fo, sd in octs:
            acc += a * np.clip(_noise_chunk(c * fo, sd), -1.0, 1.0)
    return (out / np.float32(total)).reshape(p.shape[:-1])


# --- rasterisation --------------------------------------------------------------------------------------------------
def rasterize(uv, w, h):
    """Pixel centres of the UV triangles uv (n, 3, 2), 0..1 -> (tri (h, w) int32, -1 where uncovered; bary (h, w, 3)
    float32). Edges count as inside; the first triangle that covers a pixel keeps it."""
    tri = np.full((h, w), -1, dtype=np.int32)
    bary = np.zeros((h, w, 3), dtype=np.float32)
    p = np.asarray(uv, dtype=np.float64) * (w, h)
    eps = 1e-7
    for n, t in enumerate(p):
        (x0, y0), (x1, y1), (x2, y2) = t
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        lo = np.maximum(np.floor(t.min(axis=0) - 0.5).astype(int), 0)
        hi = np.minimum(np.ceil(t.max(axis=0) - 0.5).astype(int), (w - 1, h - 1))
        if (hi < lo).any():
            continue
        ys, xs = np.mgrid[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
        cx, cy = xs + 0.5, ys + 0.5
        a = ((y1 - y2) * (cx - x2) + (x2 - x1) * (cy - y2)) / den
        b = ((y2 - y0) * (cx - x2) + (x0 - x2) * (cy - y2)) / den
        c = 1.0 - a - b
        sub = tri[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
        ins = (a >= -eps) & (b >= -eps) & (c >= -eps) & (sub < 0)
        if ins.any():
            sub[ins] = n
            bary[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1][ins] = np.stack([a[ins], b[ins], c[ins]], axis=-1)
    return tri, bary


def interpolate(tri, bary, corner):
    """Per-corner attribute corner (n, 3[, k]) at the pixels of tri/bary (any leading shape) -> float32, 0 where
    uncovered."""
    corner = np.asarray(corner, dtype=np.float32)
    extra = corner.shape[2:]
    out = np.zeros(tri.shape + extra, dtype=np.float32)
    m = tri >= 0
    idx, b = tri[m], bary[m]
    vals = np.empty((len(idx),) + extra, dtype=np.float32)
    for s in range(0, len(idx), CHUNK):
        c = corner[idx[s:s + CHUNK]]
        bb = b[s:s + CHUNK].reshape((-1, 3) + (1,) * len(extra))
        vals[s:s + CHUNK] = (c * bb).sum(axis=1)
    out[m] = vals
    return out


def gather(tri, face, fill=-1):
    """Per-face attribute face (n[, k]) at the pixels of tri; fill where uncovered."""
    face = np.asarray(face)
    out = np.full(tri.shape + face.shape[1:], fill, dtype=face.dtype)
    m = tri >= 0
    out[m] = face[tri[m]]
    return out


# --- normals --------------------------------------------------------------------------------------------------------
def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def rnm(base, detail):
    """Reoriented normal mapping: detail (tangent space, -1..1) laid over base (-1..1) -> unit vectors."""
    t = base + np.array([0.0, 0.0, 1.0], dtype=np.float32)
    u = detail * np.array([-1.0, -1.0, 1.0], dtype=np.float32)
    r = t * ((t * u).sum(axis=-1, keepdims=True) / np.maximum(t[..., 2:3], 1e-6)) - u
    return _unit(r).astype(np.float32)


def _slope(hgt, P, mask, axis, texel_m):
    """dh/ds along the image axis (1: +u, 0: +v) in metres per metre of surface: central differences, one-sided at
    island borders (a neighbour farther than 3 texels in space belongs to another island), 0 without a neighbour."""
    def shift(a, k):  # a[i + k] along axis, edge pixels repeated (masked out below)
        idx = np.clip(np.arange(a.shape[axis]) + k, 0, a.shape[axis] - 1)
        return np.take(a, idx, axis=axis)
    hp, hm = shift(hgt, 1), shift(hgt, -1)
    Pp, Pm = shift(P, 1), shift(P, -1)
    n = hgt.shape[axis]
    edge_p = (np.arange(n) == n - 1)
    edge_m = (np.arange(n) == 0)
    if axis == 1:
        edge_p, edge_m = edge_p[None, :], edge_m[None, :]
    else:
        edge_p, edge_m = edge_p[:, None], edge_m[:, None]
    lim = 3.0 * texel_m
    dp = np.linalg.norm(Pp - P, axis=-1)
    dm = np.linalg.norm(P - Pm, axis=-1)
    okp = mask & shift(mask, 1) & ~edge_p & (dp < lim)
    okm = mask & shift(mask, -1) & ~edge_m & (dm < lim)
    both = okp & okm
    dh = np.where(both, hp - hm, np.where(okp, hp - hgt, np.where(okm, hgt - hm, 0.0)))
    ds = np.where(both, dp + dm, np.where(okp, dp, np.where(okm, dm, 0.0)))
    return np.where(ds > 1e-12, dh / np.maximum(ds, 1e-12), 0.0).astype(np.float32)


def height_normal(hgt, P, mask, texel_m):
    """Tangent-space normal (-1..1) of a detail height field (metres) over the UV grid: (-dh/du, -dh/dv, 1)
    normalised, the slopes measured against the surface distance of neighbouring texels (P)."""
    su = _slope(hgt, P, mask, 1, texel_m)
    sv = _slope(hgt, P, mask, 0, texel_m)
    return _unit(np.stack([-su, -sv, np.ones_like(su)], axis=-1)).astype(np.float32)


# --- edges in world units -------------------------------------------------------------------------------------------
EDGE_REACH = 0.04  # m: how far from an edge the distances are measured (farther: FAR)
EDGE_WEAK = 0.01   # m: a weak edge (strength s) counts as (1 - s) * EDGE_WEAK farther away
FAR = 1.0          # m: no edge within EDGE_REACH
WELD = 1e-5        # m: corners closer than this are one vertex (vertices split at UV seams or hard edges)


def _edge_strength(theta, hard, radius):
    """0..1 per mesh edge: how much of a worn edge it is. theta: dihedral angle (degrees); hard: the corner normals
    split there (a shading edge); radius: the bend radius a smooth-shaded edge stands for (m, the narrower face's
    height over the edge / theta). Hard edges count from 8 degrees; smooth ones from 35 (a low poly's 90-degree edge
    under smooth normals), or from 4 when the faces are narrow (bevel segments, radius under 8-30 mm: pressed steel
    is rounded 5-15 mm and wears there); cylinder facets (radius of centimetres) stay smooth."""
    hard_s = smoothstep(8.0, 35.0, theta)
    smooth_s = np.maximum(smoothstep(35.0, 70.0, theta),
                          smoothstep(4.0, 20.0, theta) * (1.0 - smoothstep(0.008, 0.03, radius)))
    return np.where(hard, hard_s, smooth_s)


class Edges:
    """The feature edges of a triangle mesh in world space, per connected piece: convex ones (where paint chips and
    hands wear), concave ones (where grime collects) and corners (three or more convex edges), each with a strength
    from its dihedral angle (_edge_strength). query() measures per point the distance to the nearest of each kind on
    its own piece, in metres; with them wear and grime get widths in millimetres, independent of the bake."""

    def __init__(self, P, N=None, reach=EDGE_REACH):
        P = np.asarray(P, np.float64).reshape(-1, 3, 3)
        n = len(P)
        self.reach = float(reach)
        uniq, vid = np.unique(np.round(P.reshape(-1, 3) / WELD).astype(np.int64), axis=0, return_inverse=True)
        vid = vid.reshape(n, 3)
        nv = len(uniq)
        # pieces over the welded corners: a mesh split at its hard edges or seams stays one piece
        self.tri_piece = piece = components(vid) if n else np.zeros(0, np.int64)
        fn = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        a2 = np.linalg.norm(fn, axis=1)
        fn = fn / np.maximum(a2, 1e-30)[:, None]
        t = np.repeat(np.arange(n), 3)
        k = np.tile(np.arange(3), n)
        va, vb = vid[t, k], vid[t, (k + 1) % 3]
        ok = (a2[t] > 1e-14) & (va != vb)
        t, k, va, vb = t[ok], k[ok], va[ok], vb[ok]
        code = np.minimum(va, vb) * nv + np.maximum(va, vb)
        o = np.argsort(code, kind="stable")
        code, t, k = code[o], t[o], k[o]
        start = np.flatnonzero(np.r_[True, code[1:] != code[:-1]])
        count = np.diff(np.r_[start, len(code)])
        pair = start[count == 2]  # manifold edges; borders and non-manifold edges wear nothing
        t1, k1, t2, k2 = t[pair], k[pair], t[pair + 1], k[pair + 1]
        a, b = P[t1, k1], P[t1, (k1 + 1) % 3]
        nA, nB = fn[t1], fn[t2]
        theta = np.degrees(np.arccos(np.clip((nA * nB).sum(1), -1.0, 1.0)))
        convex = (nA * (P[t2, (k2 + 2) % 3] - a)).sum(1) < 0.0
        length = np.maximum(np.linalg.norm(b - a, axis=1), 1e-12)
        radius = np.minimum(a2[t1], a2[t2]) / length / np.maximum(np.radians(theta), 1e-6)
        if N is not None:
            N = np.asarray(N, np.float64).reshape(-1, 3, 3)
            N = N / np.maximum(np.linalg.norm(N, axis=-1, keepdims=True), 1e-12)
            ia, ib = vid[t1, k1], vid[t1, (k1 + 1) % 3]
            ja = np.where(vid[t2, k2] == ia, k2, (k2 + 1) % 3)
            jb = np.where(vid[t2, k2] == ib, k2, (k2 + 1) % 3)
            hard = np.minimum((N[t1, k1] * N[t2, ja]).sum(1), (N[t1, (k1 + 1) % 3] * N[t2, jb]).sum(1)) < 0.996
        else:
            hard = np.ones(len(t1), bool)
        s = _edge_strength(theta, hard, radius)
        pc = piece[t1]
        cv = convex & (s > 0.05)
        cc = ~convex & (s > 0.05)
        vsum = np.zeros(nv)  # corners: where convex edges meet that do not just continue one another
        strong = convex & (s > 0.3)
        np.add.at(vsum, vid[t1, k1][strong], s[strong])
        np.add.at(vsum, vid[t1, (k1 + 1) % 3][strong], s[strong])
        cs = smoothstep(2.2, 3.0, vsum)
        cvid = np.flatnonzero(cs > 0.05)
        cpos = uniq[cvid] * WELD
        vpiece = np.zeros(nv, np.int64)
        vpiece[vid.ravel()] = np.repeat(piece, 3)
        self.a = np.concatenate([a[cv], a[cc], cpos]).astype(np.float32)
        self.b = np.concatenate([b[cv], b[cc], cpos]).astype(np.float32)
        self.s = np.concatenate([s[cv], s[cc], cs[cvid]]).astype(np.float32)
        self.kind = np.concatenate([np.zeros(cv.sum(), np.int8), np.ones(cc.sum(), np.int8),
                                    np.full(len(cvid), 2, np.int8)])
        self.piece = np.concatenate([pc[cv], pc[cc], vpiece[cvid]])
        self.counts = (int(cv.sum()), int(cc.sum()), len(cvid))
        self._grid(P)

    def _grid(self, P):
        """Entries (segments, corners) hashed into cubic cells of size reach, each into every cell its box grown by
        reach touches: a point finds every entry within reach in its own cell."""
        r = self.reach
        self.lo = (P.reshape(-1, 3).min(0) - 2.0 * r).astype(np.float64) if len(P) else np.zeros(3)
        hi = P.reshape(-1, 3).max(0) + 2.0 * r if len(P) else np.ones(3)
        self.dims = np.maximum(np.ceil((hi - self.lo) / r).astype(np.int64), 1)
        m = len(self.s)
        if not m:
            self.keys, self.ent = np.zeros(0, np.int64), np.zeros(0, np.int64)
            return
        c0 = np.clip(np.floor((np.minimum(self.a, self.b) - r - self.lo) / r).astype(np.int64), 0, self.dims - 1)
        c1 = np.clip(np.floor((np.maximum(self.a, self.b) + r - self.lo) / r).astype(np.int64), 0, self.dims - 1)
        ext = c1 - c0 + 1
        cnt = ext.prod(1)
        ent = np.repeat(np.arange(m), cnt)
        off = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        e = ext[ent]
        cz = off % e[:, 2]
        cy = (off // e[:, 2]) % e[:, 1]
        cx = off // (e[:, 2] * e[:, 1])
        cell = c0[ent] + np.stack([cx, cy, cz], 1)
        keys = self._key(self.piece[ent], cell)
        o = np.argsort(keys, kind="stable")
        self.keys, self.ent = keys[o], ent[o]

    def _key(self, piece, cell):
        d = self.dims
        return ((piece * d[0] + cell[:, 0]) * d[1] + cell[:, 1]) * d[2] + cell[:, 2]

    def query(self, p, tri):
        """(k, 3) float32: per point p (k, 3) on triangle tri (k,) the distance in metres to the nearest convex edge,
        concave edge and corner of its piece, each weak one (1 - strength) * EDGE_WEAK farther; FAR beyond reach."""
        p = np.asarray(p, np.float32)
        out = np.full((len(p), 3), FAR, np.float32)
        if not len(p) or not len(self.keys):
            return out
        r = self.reach
        cell = np.clip(np.floor((p - self.lo) / r).astype(np.int64), 0, self.dims - 1)
        keys = self._key(self.tri_piece[np.asarray(tri, np.int64)], cell)
        o = np.argsort(keys, kind="stable")
        ks = keys[o]
        uk, st = np.unique(ks, return_index=True)
        en = np.r_[st[1:], len(ks)]
        lo, hi = np.searchsorted(self.keys, uk, "left"), np.searchsorted(self.keys, uk, "right")
        for i in np.flatnonzero(hi > lo):
            rows = o[st[i]:en[i]]
            e = self.ent[lo[i]:hi[i]]
            A, AB = self.a[e], self.b[e] - self.a[e]
            AP = p[rows][:, None, :] - A[None]
            tt = np.clip((AP * AB[None]).sum(-1) / np.maximum((AB * AB).sum(-1), 1e-20)[None], 0.0, 1.0)
            d = np.linalg.norm(AP - tt[..., None] * AB[None], axis=-1) + (1.0 - self.s[e])[None] * EDGE_WEAK
            kd = self.kind[e]
            for j in range(3):
                cols = kd == j
                if cols.any():
                    out[rows, j] = np.minimum(out[rows, j], d[:, cols].min(1))
        return np.where(out > r + EDGE_WEAK, FAR, out).astype(np.float32)


# --- layers ---------------------------------------------------------------------------------------------------------
TONE_MEAN = 0.27  # mean of the grain tone below (rings, fibres, figure)
LUM = np.array([0.2126, 0.7152, 0.0722], np.float32)


def _uniform(*ints):
    """Uniform floats in [0, 1) hashed from integer arrays (broadcast)."""
    h = np.zeros(np.broadcast(*[np.asarray(i) for i in ints]).shape, np.uint64)
    for i in ints:
        h = _mix64(h ^ np.asarray(i, dtype=np.int64).astype(np.uint64))
    return (h >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def lines(al, ac, seed, density, texel, stripe, cell, width, short=2.0):
    """Sparse straight lines in a surface frame (al along, ac across, same unit as stripe, cell, width, texel): the
    across axis is cut into stripes, the along axis into cells (shifted per stripe); each stripe cell holds one line
    with probability density, at a random place across, with a random start and length along (length^short of the
    cell: many short ones, few long) and strength. -> (k,) coverage 0..1, box-filtered over one texel, ends tapered."""
    si = np.floor(ac / stripe).astype(np.int64)
    shift = _uniform(si, seed, 1) * cell
    ci = np.floor((al + shift) / cell).astype(np.int64)
    on = _uniform(si, ci, seed, 2) < density
    off = (si + 0.15 + 0.7 * _uniform(si, ci, seed, 3)) * stripe
    ln = (0.04 + 0.96 * _uniform(si, ci, seed, 4) ** short) * cell
    a0 = ci * cell - shift + _uniform(si, ci, seed, 5) * (cell - ln)
    t = al - a0
    taper = smoothstep(0.0, 0.15 * ln, t) * smoothstep(0.0, 0.15 * ln, ln - t)
    w = max(width, texel)
    cover = np.clip((0.5 * w + 0.5 * texel - np.abs(ac - off)) / texel, 0.0, 1.0) * min(1.0, width / texel)
    strength = 0.5 + 0.5 * _uniform(si, ci, seed, 6)
    return np.where(on, cover * taper * strength, 0.0).astype(np.float32)


def _dirs(seed, n=3):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        d = rng.normal(size=3)
        d /= np.linalg.norm(d)
        a = np.cross(d, (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (1.0, 0.0, 0.0))
        a /= np.linalg.norm(a)
        out.append((d, a, np.cross(d, a)))
    return out


def _grain_axis(pr, n, a1, a2):
    """Per texel the fibre direction in the surface: the part's longest axis projected into it, the second one
    where the longest stands (nearly) normal to the surface; grain_axis 'x'/'y'/'z' fixes the axis."""
    if pr["grain_axis"] != "auto":
        a = np.zeros(3)
        a["xyz".index(pr["grain_axis"])] = 1.0
        a1 = np.broadcast_to(a, n.shape)
        a2 = np.broadcast_to(np.roll(a, 1), n.shape)
    g = a1 - (a1 * n).sum(-1, keepdims=True) * n
    g2 = a2 - (a2 * n).sum(-1, keepdims=True) * n
    weak = np.linalg.norm(g, axis=-1) < 0.5
    return _unit(np.where(weak[:, None], g2, g))


def _fibre_frame(pr, a1, a2, n=None):
    """(fibre axis, second, third) per texel: the piece's longest and second axis, or grain_axis and the next one.
    With n: on faces across the fibre axis (the ends of a box modelled as one piece) the second axis carries the
    fibres, as in _grain_axis, so streaks run along those faces' boards instead of making blots."""
    if pr["grain_axis"] != "auto":
        a = np.zeros(3)
        a["xyz".index(pr["grain_axis"])] = 1.0
        a1 = np.broadcast_to(a, np.shape(a1))
        a2 = np.broadcast_to(np.roll(a, 1), np.shape(a1))
    if n is not None:
        a1, a2 = np.broadcast_to(a1, np.shape(n)), np.broadcast_to(a2, np.shape(n))
        across = np.abs((_unit(np.asarray(a1, np.float64)) * n).sum(-1, keepdims=True)) > 0.866  # |g| < 0.5
        a1, a2 = np.where(across, a2, a1), np.where(across, a1, a2)
    fa = _unit(np.asarray(a1, np.float64))
    fb = _unit(a2 - (a2 * fa).sum(-1, keepdims=True) * fa)
    return fa, fb, np.cross(fa, fb)


# --- custom layers: mask expressions (materials.py 'layers') -------------------------------------------------------
MASK_INPUTS = ("ao", "cavity", "curvature", "convex", "x", "y", "z", "height", "up", "nx", "ny", "nz", "wear", "grip",
               "edge")
MASK_FUNCS = {"noise": (1, 2), "smoothstep": (3, 3), "step": (2, 2), "clip": (3, 3), "mix": (3, 3), "min": (2, 2),
              "max": (2, 2), "abs": (1, 1), "sin": (1, 1), "cos": (1, 1)}
_BIN = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide, ast.Pow: np.power}
_CMP = {ast.Lt: np.less, ast.LtE: np.less_equal, ast.Gt: np.greater, ast.GtE: np.greater_equal}
_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call, ast.Name, ast.Constant, ast.Load, ast.USub,
          ast.UAdd, *_BIN, *_CMP)


def check_mask(expr):
    """None when expr is a mask expression layers can use, else what is wrong (with a suggestion)."""
    if not isinstance(expr, str) or not expr.strip():
        return "mask must be an expression, e.g. 'smoothstep(0.7, 0.9, up) * noise(5)'"
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as e:
        return f"syntax error at column {e.offset}"
    for n in ast.walk(tree):
        if not isinstance(n, _NODES):
            return f"{type(n).__name__} is not allowed (numbers, + - * / **, < <= > >=, {', '.join(MASK_FUNCS)})"
        if isinstance(n, ast.Constant) and (isinstance(n.value, bool) or not isinstance(n.value, (int, float))):
            return f"{n.value!r}: only numbers"
        if isinstance(n, ast.Compare) and len(n.ops) != 1:
            return "one comparison at a time (a < b, not a < b < c)"
        if isinstance(n, ast.Name) and n.id not in MASK_INPUTS and n.id not in MASK_FUNCS:
            close = difflib.get_close_matches(n.id, MASK_INPUTS + tuple(MASK_FUNCS), n=1, cutoff=0.5)
            return (f"unknown name {n.id!r}" + (f"; did you mean {close[0]!r}?" if close else "")
                    + f" (inputs: {', '.join(MASK_INPUTS)})")
        if isinstance(n, ast.Call):
            f = n.func.id if isinstance(n.func, ast.Name) else None
            if f not in MASK_FUNCS or n.keywords:
                return f"calls: {', '.join(MASK_FUNCS)} with plain arguments"
            lo, hi = MASK_FUNCS[f]
            if not lo <= len(n.args) <= hi:
                return f"{f} takes {lo if lo == hi else f'{lo} or {hi}'} argument{'s' if hi > 1 else ''}"
            if f == "noise" and not all(isinstance(x, ast.Constant) for x in n.args):
                return "noise(frequency[, seed]): numbers (cycles per metre)"
        if isinstance(n, ast.Name) and n.id in MASK_FUNCS and not _called(tree, n):
            return f"{n.id} is a function: {n.id}(...)"
    return None


def _called(tree, name):
    return any(isinstance(c, ast.Call) and c.func is name for c in ast.walk(tree))


def eval_mask(expr, env, q, ny, seed):
    """The mask (k,) within 0..1 of expression expr over the texels' inputs env (arrays (k,)); q: positions for
    noise() (in units of the preset's scale), ny its Nyquist limit."""
    k = len(q)

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return np.float32(n.value)
        if isinstance(n, ast.Name):
            return env[n.id]
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.Compare):
            return _CMP[type(n.ops[0])](ev(n.left), ev(n.comparators[0])).astype(np.float32)
        f, a = n.func.id, n.args
        if f == "noise":  # 0..1, mean 0.5: fbm in 3D over the position, like the presets' own patterns
            sd = int(a[1].value) if len(a) > 1 else 0
            return np.clip(0.5 + 1.5 * fbm(q, float(a[0].value), 4, seed + 97 * sd, ny), 0.0, 1.0)
        v = [ev(x) for x in a]
        if f == "smoothstep":
            return smoothstep(v[0], v[1], v[2])
        if f == "step":
            return (np.asarray(v[1]) >= v[0]).astype(np.float32)
        if f == "clip":
            return np.clip(v[0], v[1], v[2])
        if f == "mix":
            return _lerp(v[0], v[1], v[2])
        return {"min": np.minimum, "max": np.maximum, "abs": np.abs, "sin": np.sin, "cos": np.cos}[f](*v)

    with np.errstate(all="ignore"):
        out = np.broadcast_to(np.asarray(ev(ast.parse(expr.strip(), mode="eval")), np.float32), (k,))
    return np.clip(np.nan_to_num(out), 0.0, 1.0).astype(np.float32)


def _coat(col, metal, colour, t, band=0.05):
    """A dielectric coat (dirt, rust) of strength t over the surface: on dielectrics the colour blends with t; on
    metal it flips where the coat takes over (t 0.5 +- band), so metallic stays binary and bare metal keeps its bright
    reflectance colour."""
    flip = smoothstep(0.5 - band, 0.5 + band, t)
    w = t * (1.0 - metal) + flip * metal
    return _lerp(col, np.asarray(colour, np.float32), w[:, None]), metal * (1.0 - flip)


def _expose(col, metal, colour, metallic, t):
    """A worn spot of strength t showing colour/metallic (the metal under paint, a polished edge): where it changes
    metal into dielectric or back, colour and metallic flip together (t 0.45..0.55), like the hard edge of a chip;
    otherwise the colour blends with t."""
    flip = smoothstep(0.45, 0.55, t)
    w = np.where(np.abs(metallic - metal) > 0.5, flip, t)
    return _lerp(col, np.asarray(colour, np.float32), w[:, None]), _lerp(metal, metallic, w)


def _bilinear(img, u, v):
    """img (h, w[, c]) at (u, v) in tiles (wrapping; row 0 is v = 0), bilinear."""
    h, w = img.shape[:2]
    x, y = np.mod(u, 1.0) * w - 0.5, np.mod(v, 1.0) * h - 0.5
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - x0).astype(np.float32), (y - y0).astype(np.float32)
    if img.ndim == 3:
        fx, fy = fx[:, None], fy[:, None]
    x0, y0 = x0 % w, y0 % h
    x1, y1 = (x0 + 1) % w, (y0 + 1) % h
    return (img[y0, x0] * (1 - fx) + img[y0, x1] * fx) * (1 - fy) + (img[y1, x0] * (1 - fx) + img[y1, x1] * fx) * fy


def triplanar(img, p, n, size):
    """img sampled over the world positions p (k, 3) in the three axis projections (x: y/z, y: x/z, z: x/y), blended
    by the normal n (k, 3) to the fourth power; size: (width, height) of one tile in metres. -> (k[, c]) float32."""
    wt = np.abs(np.asarray(n, np.float32)) ** 4
    wt /= np.maximum(wt.sum(-1, keepdims=True), 1e-12)
    out = None
    for ax, (i, j) in enumerate(((1, 2), (0, 2), (0, 1))):
        s = _bilinear(img, p[:, i] / size[0], p[:, j] / size[1]).astype(np.float32)
        s *= wt[:, ax][:, None] if s.ndim == 2 else wt[:, ax]
        out = s if out is None else out + s
    return out


def mip(img, factor):
    """img box-filtered down by factor (a power of two; sizes not divisible are cropped)."""
    while factor > 1 and min(img.shape[:2]) >= 2:
        h, w = img.shape[0] // 2 * 2, img.shape[1] // 2 * 2
        img = img[:h, :w]
        img = 0.25 * (img[0::2, 0::2] + img[1::2, 0::2] + img[0::2, 1::2] + img[1::2, 1::2])
        factor //= 2
    return img


COLOUR_SPREAD = 0.186  # std of the base colour's three-scale noise below (unit spread after dividing)
ROUGH_SPREAD = 0.343   # std of the roughness noise below


def _at(i, k, fn, *args, **kw):
    """fn(*args, **kw), the values of the texels i alone (expensive layers where they can show), spread to (k,)
    float32 with 0 elsewhere."""
    out = np.zeros(k, np.float32)
    if len(i):
        out[i] = fn(*args, **kw)
    return out


def _scuffed(col, metal):
    """The same surface abraded: lighter and less saturated (paint, plastic, wood), metal a little brighter."""
    lum = (col @ LUM)[:, None]
    return np.minimum((lum + (col - lum) * 0.65) * np.where(metal > 0.5, 1.12, 1.4)[:, None] + 0.008, 1.0)


def _hash01(i, j, seed):
    """Uniform pseudo-random numbers in [0, 1) per integer cell (i, j) (float arrays)."""
    h = (i.astype(np.int64) * 73856093) ^ (j.astype(np.int64) * 19349663) ^ (int(seed) * 83492791)
    h = (h ^ (h >> 13)) * 1274126177 & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 0xFFFF
    return h / 65536.0


def _material(pr, p, n, a1, a2, c, ao, curv, zmin, nyq, tx=None, geo=None):
    """Colour (k, 3), roughness, metallic, height (k,), emission (k, 3, linear times strength; None when the
    preset does not glow) and alpha (k,; None when every texel is opaque) of one preset on k texels.
    tx: the preset's base texture, either a photographed one ({'color' (h, w, 3) linear, optional 'rough', 'metal',
    'disp' (h, w), 'size' (w, h) of a tile in metres}) or the mesh's own baked texels ({'projected': True,
    'color' (k, 3), 'rough', 'metal' (k,) or None}; a None map comes from the preset, alpha always does). It replaces
    the base colour, its variation and grain, roughness and metallic, and a photographed one's displacement adds to
    the detail height; the layers above (wear, dirt, rust, scratches) stay. geo: (k, 3) metres from each texel to
    the nearest convex edge, concave edge and corner of its piece (Edges.query); None: only the curvature bake
    marks edges."""
    k = len(p)
    opt = lambda key, d=0.0: float(pr.get(key, d))  # noqa: E731 (keys newer than presets resolved before a reload)
    glow = np.asarray(pr.get("emission", (0.0, 0.0, 0.0)), np.float32) * opt("emission_strength", 1.0)
    alpha = np.full(k, opt("alpha", 1.0), np.float32)  # dirt and dust cover the see-through surface
    cover = np.ones(k, np.float32)  # how much of the glowing surface the layers below leave visible
    sc = float(pr["scale"])
    q = p / sc
    ny = nyq * sc  # in cycles per unit of q
    s = int(pr["seed"]) * 1000 + 17
    col = np.tile(np.asarray(pr["color"], dtype=np.float32), (k, 1))
    up = n[:, 2]
    geo = np.full((k, 3), FAR, np.float32) if geo is None else geo
    ed, gd, cd = geo[:, 0], geo[:, 1], geo[:, 2]
    convex_b = np.clip((curv - 0.5) * 2.0, 0.0, 1.0) if curv is not None else np.zeros(k, np.float32)
    tint = np.ones(3, np.float32)
    if tx is not None:
        pass
    elif pr["grain"] > 0.0:  # wood: the fibre frame; its tone varies in long streaks, paler where lighter (weathered)
        v = 0.6 * fbm(q, 5.0, 3, s + 1, ny) + 0.4 * fbm(q, 40.0, 3, s + 2, ny)
        g = _grain_axis(pr, n, a1, a2)
        d = p - c
        along = (d * g).sum(-1)
        e = np.cross(g, n)
        across = (d * e).sum(-1) / sc  # in the surface: the fibre lines below
        # the piece's own 3D frame (not the surface's): bands and streaks run on around its edges, as in a log
        fr = _fibre_frame(pr, a1, a2, n)
        u = np.stack([(d * f).sum(-1) / sc for f in fr], -1)
        fibre = u * np.array([0.05, 1.0, 1.0])  # 20 times longer along the fibres
        band = (0.6 * fbm(fibre, min(12.0, 0.5 * ny), 3, s + 16, ny)
                + 0.4 * fbm(fibre, min(60.0, 0.5 * ny), 3, s + 18, ny))
        # about unit spread (fbm: 0.17), multiplicative: color_var is the relative spread of the linear colour
        v = (0.3 * v + band) / 0.1325
        tint = np.array([1.0, 1.15, 1.3], np.float32)
        col *= np.exp(pr["color_var"] * np.clip(v, -3.0, 3.0)[:, None] * tint - 0.5 * (pr["color_var"] * tint) ** 2)
    else:  # large blotches, mid-size mottling and fine grain, multiplicative; the saturation drifts with them
        cv = pr["color_var"]
        v = (0.55 * fbm(q, 2.0, 2, s + 1, ny) + 0.6 * fbm(q, 9.0, 2, s + 2, ny)
             + 0.45 * fbm(q, 70.0, 2, s + 43, ny)) / COLOUR_SPREAD
        col *= np.exp(cv * np.clip(v, -3.0, 3.0) - 0.5 * cv * cv)[:, None]
        lum = (col @ LUM)[:, None]
        sat = np.clip(noise3(q * 3.0, s + 44) / 0.27, -3.0, 3.0)
        col = lum + (col - lum) * (1.0 + 0.8 * cv * sat)[:, None]
    if tx is None and opt("fade") > 0.0:  # sun and weather bleach upward surfaces most: lighter, less saturated
        f = opt("fade") * (0.3 + 0.7 * smoothstep(0.0, 0.9, up)) * (0.55 + 0.45 * smoothstep(
            -0.25, 0.25, noise3(q * 1.3, s + 45)))
        lum = (col @ LUM)[:, None]
        col = _lerp(col, (lum + (col - lum) * 0.5) * 1.2, (0.6 * f)[:, None])
    if pr["piece_var"] > 0.0:  # each piece its own tone: c (its ring centre) is the same on all its texels
        pv = np.clip(1.6 * noise3(np.asarray(c, np.float64) * 3.7 + 0.31, s + 15), -1.0, 1.0)
        col *= (1.0 + pr["piece_var"] * pv)[:, None]
    rough = np.full(k, pr["roughness"], np.float32)
    rv = pr["rough_var"]
    if rv > 0.0:  # roughness over three scales (patches, smudge-size, grain): rough_var is its spread (std)
        rough += rv * (1.0 * fbm(q, 1.8, 2, s + 3, ny) + 1.1 * fbm(q, 8.0, 2, s + 46, ny)
                       + 0.85 * fbm(q, 130.0, 2, s + 47, ny)) / ROUGH_SPREAD
    metal = np.full(k, pr["metallic"], dtype=np.float32)
    depth = pr["depth"]
    hgt = depth * 0.35 * fbm(q, 150.0, 3, s + 4, ny)
    if opt("brushed") > 0.0 and tx is None:  # fine streaks along the piece's longest axis (brushed, wiped)
        # in the piece's frame, not the face's: the streaks run on around its edges (no break at the UV seams); on
        # the faces across that axis they are a fine grain
        a1u = _unit(np.asarray(a1, np.float64))
        a3u = _unit(np.cross(a1u, np.asarray(a2, np.float64)))
        a2u = np.cross(a3u, a1u)
        x1, x2, x3 = ((q * a).sum(-1) for a in (a1u, a2u, a3u))
        fx = min(700.0, 0.7 * ny)
        st = noise3(np.stack([x1 * 2.0, x2 * fx, x3 * fx], -1), s + 53)
        st = st + 0.25 * noise3(np.stack([x1 * 5.0, x2 * 0.5 * fx, x3 * 0.5 * fx], -1), s + 54)
        rough += opt("brushed") * max(rv, 0.03) * 2.0 * st / 0.3
        col *= (1.0 + 0.03 * opt("brushed") * st)[:, None]
        hgt += depth * 0.3 * opt("brushed") * st
    if tx is not None and tx.get("projected"):  # the mesh's own baked colour (and maps): no tiling, no variation
        col = np.array(tx["color"], np.float32)
        if tx.get("rough") is not None:
            rough = np.array(tx["rough"], np.float32)
        if tx.get("metal") is not None:
            metal = np.array(tx["metal"], np.float32)
        pr = dict(pr, grain=0.0)
    elif tx is not None:  # a photographed base layer (Poly Haven), projected over the world position
        size = [float(x) * opt("texture_scale", 1.0) for x in tx["size"]]
        col = triplanar(tx["color"], p, n, size)
        if pr["piece_var"] > 0.0:
            pv = np.clip(1.6 * noise3(np.asarray(c, np.float64) * 3.7 + 0.31, s + 15), -1.0, 1.0)
            col *= (1.0 + pr["piece_var"] * pv)[:, None]
        if tx.get("rough") is not None:
            rough = triplanar(tx["rough"], p, n, size)
        if tx.get("metal") is not None:
            metal = (triplanar(tx["metal"], p, n, size) > 0.5).astype(np.float32)
        if tx.get("disp") is not None:
            hgt = hgt + opt("texture_depth", 0.002) * (triplanar(tx["disp"], p, n, size) - 0.5)
        pr = dict(pr, grain=0.0)
    if pr["dents"] > 0.0:
        hgt -= 4.0 * depth * pr["dents"] * smoothstep(0.25, 0.6, fbm(q, 18.0, 3, s + 5, ny))
    if pr["grain"] > 0.0:
        # the log's axis leans out of the board by a few degrees: the rings cut the face in arches (flat-sawn)
        ax = _unit(g + 0.06 * n)
        r = np.linalg.norm(d - (d * ax).sum(-1)[:, None] * ax, axis=-1) / sc
        spacing = pr["grain_spacing"]
        r *= 1.0 + 0.25 * fbm(q, 1.5, 2, s + 14, ny)  # growth varies: rings closer here, wider there
        r += spacing * (4.0 * fbm(q, 2.5, 2, s + 6, ny) + 0.35 * fbm(q, 14.0, 3, s + 12, ny))
        f = np.mod(r / spacing, 1.0)
        fade = 1.0 - smoothstep(0.25, 0.5, NYQUIST / (spacing * ny))  # rings narrower than 4 texels fade out
        late = smoothstep(0.62, 0.86, f) * (1.0 - smoothstep(0.9, 1.0, f)) * fade
        fx = min(900.0, 0.8 * ny)
        streak = noise3(u * np.array([25.0, fx, fx]), s + 7) * 0.5 + 0.5
        tone = (0.2 * smoothstep(0.2, 0.9, f) * fade + 0.35 * late + 0.3 * streak) * (0.7 + 0.6 * np.abs(
            fbm(q, 6.0, 2, s + 13, ny)))  # earlywood to latewood, fibre streaks, patches of stronger figure
        col *= (1.0 - pr["grain"] * (tone - TONE_MEAN))[:, None]  # about the mean: color stays the average
        texel = NYQUIST / ny
        fib = lines(along / sc, across, s + 50, 0.6, texel, 0.003, 0.4, 0.0005, short=0.5)  # long thin dark fibres
        col *= (1.0 - 0.7 * pr["grain"] * fib)[:, None]
        hgt -= depth * pr["grain"] * 0.5 * fib
        rough += 0.06 * late
        hgt -= depth * pr["grain"] * (0.8 * late + 0.3 * streak)
    if opt("weave") > 0.0 or opt("pores") > 0.0:  # woven threads and pores in the piece's fibre frame, metres
        fr = _fibre_frame(pr, a1, a2, n)
        wu, wv = (((p - c) * f).sum(-1) for f in fr[:2])
        texels = lambda period: NYQUIST / (period * nyq)  # noqa: E731 (1 / texels per period)
        if opt("weave") > 0.0:
            sp = opt("weave_spacing", 0.002)
            fw = 1.0 - smoothstep(0.25, 0.5, texels(sp))  # threads narrower than 4 texels fade out
            cu, cv_ = 0.5 + 0.5 * np.cos(2.0 * np.pi * wu / sp), 0.5 + 0.5 * np.cos(2.0 * np.pi * wv / sp)
            # over / under alternates like a checkerboard; the switch is smooth so the height has no step at the cell edges
            t = smoothstep(-1.0, 1.0, np.cos(np.pi * wu / sp) * np.cos(np.pi * wv / sp))
            gap = 1.0 - np.maximum(cu, cv_)
            wa = opt("weave") * fw
            hgt += (wa * depth * (t * cu + (1.0 - t) * cv_)).astype(np.float32)
            col *= (1.0 - 0.1 * wa * gap)[:, None]
            rough += (0.05 * wa * gap).astype(np.float32)
        if opt("pores") > 0.0:
            ps = opt("pore_size", 0.0015)
            cs = 3.0 * ps
            iu, iv = np.floor(wu / cs), np.floor(wv / cs)
            hu, hv, hr = (_hash01(iu, iv, s + z) for z in (1, 2, 3))
            fp = 1.0 - smoothstep(0.25, 0.5, texels(cs))
            cx, cy = (iu + 0.5 + (hu - 0.5) * 2.0 / 3.0) * cs, (iv + 0.5 + (hv - 0.5) * 2.0 / 3.0) * cs  # pore stays inside its cell
            dist = np.hypot(wu - cx, wv - cy)
            dimple = (1.0 - smoothstep(0.0, 0.5 * ps, dist)) * (hr > 0.7) * fp  # a pore where the cell's value is high
            pa = opt("pores")
            hgt -= (pa * depth * dimple).astype(np.float32)
            col *= (1.0 - 0.15 * pa * dimple)[:, None]
            rough += (0.1 * pa * dimple).astype(np.float32)
    ww = opt("wear_width", 0.005)
    if pr["edge_dirt"] > 0.0 and (curv is not None or bool((ed < FAR).any())):  # grime along edges, worn below
        convex = np.maximum(convex_b, np.exp(-ed / (1.5 * ww)))
        eb = fbm(q, 8.0, 3, s + 17, ny) * 0.5 + 0.5
        em = np.clip(smoothstep(0.0, 0.35, convex) * (0.4 + 1.2 * eb) * pr["edge_dirt"], 0.0, 1.0)
        col, metal = _coat(col, metal, pr["dirt_color"], 0.7 * em, 0.01)  # slow masks: a narrow flip on metal
        rough = _lerp(rough, pr["dirt_roughness"], 0.5 * em)
        cover *= 1.0 - 0.7 * em
    wm = np.zeros(k, np.float32)
    halo = np.zeros(k, np.float32)
    exposing = abs(pr["wear_metallic"] - pr["metallic"]) > 0.5  # paint over metal: chips with hard borders
    if pr["wear"] > 0.0:
        # distance from the edge in units of wear_width; the curvature bake's edges (high poly detail) count as 0
        cb = smoothstep(0.05, 0.6, convex_b)
        dn = np.minimum(ed / ww, np.where(cb > 0.0, 1.0 - cb, FAR / ww))
        i = np.flatnonzero(dn < 2.5)
        if len(i):
            qi = q[i]
            # how far the wear reaches here: stretches of edge worn wide, others hardly, and within them chips and
            # gaps of a centimetre or two (a bevel strip lies within a millimetre of its edges: without them it would
            # wear through along its whole length); corners most
            along = (1.4 * fbm(qi, 8.0, 2, s + 8, ny) + 2.0 * fbm(qi, 40.0, 2, s + 56, ny)
                     + 1.5 * pr["wear"] - 0.85)
            rag = fbm(qi, sc / (0.8 * ww), 3, s + 52, ny, gain=0.6) / 0.17  # ragged border, at the width's scale
            lim = (along + 0.25 * rag) * (1.0 + 1.2 * np.exp(-cd[i] / (1.5 * ww)))
            if exposing:
                wm[i] = smoothstep(-0.06, 0.06, lim - dn[i])
                halo[i] = smoothstep(-0.3, 0.0, 1.3 * lim - dn[i]) * (1.0 - wm[i])
            else:  # worn smooth: lighter, polished, a soft gradient
                wm[i] = np.clip(1.0 - dn[i] / np.maximum(1.5 * lim, 1e-3), 0.0, 1.0) * min(1.0, 1.6 * pr["wear"])
        col, metal = _expose(col, metal, pr["wear_color"], pr["wear_metallic"], wm)
        rough = _lerp(rough, pr["wear_roughness"], wm)
        hgt -= depth * pr["chip"] * wm
        cover *= 1.0 - wm
        if exposing:  # scuffed paint around the chips
            col = _lerp(col, _scuffed(col, metal), (0.25 * halo)[:, None])
            rough = rough + 0.06 * halo
    gm = np.zeros(k, np.float32)
    gw = np.zeros(k, np.float32)  # around the grips, wider: where hands smudge and things scrape
    gp = pr.get("grip_points")
    if gp and pr.get("grip", 0.0) > 0.0:  # hands: polished, the material under the coat shows, no dirt
        g = np.asarray(gp, np.float64).reshape(-1, 3)
        dist = np.sqrt(((p[:, None, :] - g[None]) ** 2).sum(-1)).min(1)
        rad = opt("grip_radius", 0.08)
        close = (1.0 - smoothstep(0.2 * rad, rad, dist)) * pr["grip"]
        gb = fbm(q, 40.0, 3, s + 22, ny, gain=0.6) / 0.17
        gw = (1.0 - smoothstep(rad, 2.5 * rad, dist)) * pr["grip"]
        if exposing:  # the coat rubbed through in ragged patches
            gm = smoothstep(-0.05, 0.05, 1.5 * close - 0.65 + 0.45 * gb * np.minimum(close / 0.3, 1.0))
            col, metal = _expose(col, metal, pr["wear_color"], pr["wear_metallic"], 0.8 * gm)
        else:  # no hard border: metal polished brighter, wood and plastics darkened by hand grease
            gm = np.clip(1.6 * close * (0.75 + 0.25 * np.clip(gb, -2.0, 2.0)), 0.0, 1.0)
            shine = _lerp(col, np.asarray(pr["wear_color"], np.float32), (0.5 * gm)[:, None])
            col = np.where((metal > 0.5)[:, None], shine, col * (1.0 - 0.12 * gm)[:, None])
        rough = _lerp(rough, 0.6 * pr["wear_roughness"], np.maximum(gm, 0.5 * close))  # polished by hands
        cover *= 1.0 - 0.8 * gm
    cav = smoothstep(0.15, 0.7, 1.0 - ao) if ao is not None else np.zeros(k, np.float32)
    dirt = pr["dirt"]
    if dirt > 0.0:  # grime in cavities and inside corners, towards the floor; broken up
        low = 1.0 - smoothstep(0.0, 0.12, p[:, 2] - zmin)
        groove = np.exp(-gd / (0.5 * opt("dirt_width", 0.012)))
        base = 1.2 * cav + 0.8 * groove + 0.5 * low
        i = np.flatnonzero(base > 0.0)  # the noise only where there is grime to break up
        nb = _at(i, k, lambda: fbm(q[i], 4.0, 3, s + 9, ny) * 0.5 + 0.5)
        fine = _at(i, k, lambda: fbm(q[i], 45.0, 2, s + 19, ny))
        dm = np.clip(base * dirt * 2.0 * (0.4 + 1.2 * nb) * (1.0 + 0.5 * fine), 0.0, 1.0) * 0.9
        dm *= (1.0 - gm) * (1.0 - 0.8 * wm)
        # a coat on dielectrics; on bare metal a film, duller and a little darker, that stays metal (a crust that
        # flips it to a dielectric breaks into dark blobs on any face in the dark, hidden ones too)
        col = _lerp(col, np.asarray(pr["dirt_color"], np.float32), (0.85 * dm * (1.0 - metal))[:, None])
        col *= (1.0 - 0.08 * dm * metal)[:, None]
        rough = _lerp(rough, pr["dirt_roughness"], dm)
        cover *= 1.0 - 0.85 * dm
        alpha += (1.0 - alpha) * dm
        da = dirt * opt("dust", 0.5)
        top = smoothstep(0.5, 0.95, up)
        i = np.flatnonzero(top > 0.0) if da > 0.0 else []
        if len(i):  # dust settles on upward faces, more in sheltered spots, not where hands keep it off; it thins
            # out towards the convex edges (by distance alone: the same all along an edge, where a UV seam may run)
            dz = _at(i, k, lambda: smoothstep(-0.12, 0.2, fbm(q[i], 6.0, 3, s + 55, ny)))  # in patches
            du = np.clip(top * da * 2.2 * (0.15 + 1.1 * dz) * (0.8 + 0.5 * cav) * (1.0 - gm)
                         * smoothstep(0.0, 2.0 * ww, ed) * (1.0 - 0.7 * dm), 0.0, 0.75)  # on thick grime it is grime
            col, metal = _coat(col, metal, pr.get("dust_color", (0.32, 0.3, 0.27)), 0.6 * du)
            rough = _lerp(rough, 0.92, du)
            cover *= 1.0 - 0.6 * du
            alpha += (1.0 - alpha) * du
        sa = dirt * opt("smudges", 0.5)
        if sa > 0.0:  # handling marks and dried water: mostly a change of gloss
            wob = noise3(q * 3.0, s + 48)
            b = fbm(q + 0.05 * wob[:, None], 9.0, 2, s + 49, ny)
            near = np.clip(0.35 + np.exp(-ed / 0.05) + gw, 0.0, 1.0)
            sm_ = np.clip(smoothstep(0.06, 0.3, b) * near * sa * 1.6, 0.0, 1.0)
            rough = rough + sm_ * (0.15 - 0.27 * smoothstep(0.45, 0.65, rough))  # grease dulls gloss, shines matte
            col *= (1.0 - 0.06 * sm_ * (1.0 - metal))[:, None]  # on bare metal only the gloss changes
            patch = smoothstep(0.05, 0.35, noise3(q * 1.5, s + 51))  # dried drops: thin rings, in some places
            i = np.flatnonzero(patch > 0.0)
            ring = _at(i, k, lambda: 1.0 - smoothstep(0.0, 0.025, np.abs(fbm(q[i], 5.0, 2, s + 50, ny))))
            rm = ring * patch * sa * (0.5 + 0.5 * smoothstep(-0.2, 0.7, up))
            rough = rough + 0.12 * rm
            col = _lerp(col, _scuffed(col, metal), (0.15 * rm)[:, None])
    if pr["rust"] > 0.0:
        rn = fbm(q, 6.0, 4, s + 10, ny) * 0.5 + 0.5
        rm = smoothstep(0.45, 0.7, (0.6 * cav + 0.5 * rn + 0.6 * halo) * pr["rust"] * 1.8)
        col, metal = _coat(col, metal, pr["rust_color"], rm)
        rough = _lerp(rough, 0.85, rm)
        cover *= 1.0 - rm
        hgt += depth * 0.6 * rm * (fbm(q, 200.0, 2, s + 11, ny) * 0.5 + 0.5)
    if pr["scratches"] > 0.0:  # in clusters near edges, on top faces and around grips; mostly a change of gloss
        amt = pr["scratches"]
        texel = NYQUIST / ny
        clus = smoothstep(0.0, 0.45, fbm(q, 4.0, 2, s + 20, ny))
        dens = np.clip((0.05 + 0.95 * clus) * (0.6 + 0.6 * np.exp(-ed / 0.03) + 0.4 * smoothstep(0.6, 0.95, up))
                       + 0.6 * gw, 0.0, 1.0)
        sm = np.zeros(k, np.float32)
        deep = np.zeros(k, np.float32)
        i = np.flatnonzero(dens * amt > 0.02)
        if len(i):
            qi, ni, di = q[i], n[i], dens[i]
            fam = smoothstep(-0.12, 0.12, noise3(qi * 1.2, s + 23))  # which of two directions rules a patch
            ln = opt("scratch_len", 0.12) / sc
            si, dp = np.zeros(len(i), np.float32), np.zeros(len(i), np.float32)
            for j, (dv, _e1, _e2) in enumerate(_dirs(s + 20)):
                dt = _unit(dv - (ni @ dv)[:, None] * ni)  # in the surface: straight lines on flat faces
                al, ac = (qi * dt).sum(-1), (qi * np.cross(ni, dt)).sum(-1)
                wj = di * (fam if j == 0 else (1.0 - fam) if j == 1 else 0.3)
                m1 = lines(al, ac, s + 21 + j, 1.2 * amt * wj, texel, 0.012, ln, 0.00035)
                si = np.maximum(si, m1 * (0.5 + 0.5 * wj))
                if j < 2:  # a few deeper ones through the coat
                    dp = np.maximum(dp, lines(al, ac, s + 31 + j, 0.12 * amt * wj, texel, 0.03, 0.6 * ln, 0.0005))
                else:  # short scuffs, dense where things rub
                    si = np.maximum(si, 0.5 * di * lines(al, ac, s + 34, 0.8 * amt * di, texel, 0.003, 0.012,
                                                         0.0002, short=1.0))
            sm[i], deep[i] = si, dp
        exp_s = abs(pr["scratch_metallic"] - pr["metallic"]) > 0.5
        if exp_s:  # through the paint: scuffed paint, the deep ones show the metal
            col = _lerp(col, _scuffed(col, metal), (0.7 * sm)[:, None])
            rough = rough + 0.2 * sm
            col, metal = _expose(col, metal, pr["scratch_color"], pr["scratch_metallic"], deep)
            rough = _lerp(rough, pr["scratch_roughness"], deep)
        else:
            col = _lerp(col, np.asarray(pr["scratch_color"], np.float32), (0.45 * np.maximum(sm, deep))[:, None])
            rough = _lerp(rough, pr["scratch_roughness"], 0.7 * np.maximum(sm, deep))
        hgt -= depth * (0.6 * sm + 1.5 * deep)
        cover *= 1.0 - 0.5 * np.maximum(sm, deep)
    layers = pr.get("layers") or ()
    if layers:  # the preset's own layers, in order, on top: masks from expressions over the texel inputs
        convex = np.clip(((curv if curv is not None else 0.5) - 0.5) * 2.0, 0.0, 1.0)
        env = {"ao": ao if ao is not None else np.ones(k, np.float32), "cavity": cav,
               "curvature": curv if curv is not None else np.full(k, 0.5, np.float32),
               "convex": np.broadcast_to(convex, (k,)), "x": p[:, 0], "y": p[:, 1], "z": p[:, 2],
               "height": p[:, 2] - zmin, "up": n[:, 2], "nx": n[:, 0], "ny": n[:, 1], "nz": n[:, 2],
               "wear": wm, "grip": gm, "edge": ed}
        for j, lay in enumerate(layers):
            m = eval_mask(lay["mask"], env, q, ny, s + 60 + 7 * j) * float(lay.get("opacity", 1.0))
            if lay.get("metallic") is not None:  # metal or not flips with the colour, like a chip
                col, metal = _expose(col, metal, lay["color"] if lay.get("color") is not None else col.copy(),
                                     float(lay["metallic"]), m)
            elif lay.get("color") is not None:  # a coat (paint, grime, moss)
                col, metal = _coat(col, metal, lay["color"], m)
            if lay.get("roughness") is not None:
                rough = _lerp(rough, float(lay["roughness"]), m)
            if lay.get("height"):
                hgt += float(lay["height"]) * m
            if lay.get("alpha") is not None:
                alpha = _lerp(alpha, float(lay["alpha"]), m)
            if any(lay.get(k) is not None for k in ("color", "roughness", "metallic")) or lay.get("height"):
                cover *= 1.0 - m  # an alpha-only layer leaves the glow (engines add emissive regardless of alpha)
    has_alpha = pr.get("alpha_mode", "opaque") != "opaque" or any(lay.get("alpha") is not None for lay in layers)
    emit = (np.clip(cover, 0.0, 1.0)[:, None] * glow).astype(np.float32) if glow.max() > 0.0 else None
    return (np.clip(col, 0.0, 1.0).astype(np.float32), np.clip(rough, 0.02, 1.0).astype(np.float32),
            np.clip(metal, 0.0, 1.0).astype(np.float32), hgt.astype(np.float32), emit,
            np.clip(alpha, 0.0, 1.0).astype(np.float32) if has_alpha else None)


def generate(tri, bary, corner, face, maps, presets, parts, density, textures=None):
    """Texture set from a rasterized UV layout.

    tri, bary: rasterize(); corner: {'P', 'N', 'T': (n, 3, 3) world, 'S': (n, 3) tangent sign}; face: {'mat': (n,)
    preset index or -1 (keeps the baked values), 'part': (n,) index into parts}; maps: baked (h, w[, 3]) arrays, each
    optional: 'ao', 'curvature', 'normal' (0..1), 'basecolor' (linear), 'roughness', 'metallic', 'emission' (h, w, 3)
    linear times strength, 'height' (h, w) metres (the high's relief above the low); presets: resolved dicts
    (materials.resolve); parts: [{'a1', 'a2' (longest and second axis), 'c' (grain ring centre)}]; density: texels
    per metre; textures: per preset its base texture for _material (None: procedural).

    -> {'basecolor' (h, w, 3) linear, 'roughness', 'metallic' (h, w), 'normal' (h, w, 3) 0..1, 'emissive' (h, w, 3)
    linear times strength, 'height' (h, w) metres (baked relief plus the material's detail height), 'mask' (h, w),
    'opacity' (h, w; 1 where nothing is transparent), 'missing': names of baked maps whose layers were left out}."""
    h, w = tri.shape
    mask = tri >= 0
    nyq = NYQUIST * float(density)
    texel_m = 1.0 / max(float(density), 1e-9)
    mat_px = gather(tri, face["mat"])
    used = mask & (mat_px >= 0)
    missing = []
    if used.any():
        missing = [m for m in ("ao", "curvature") if maps.get(m) is None]
    a1s = np.array([p["a1"] for p in parts], dtype=np.float32).reshape(-1, 3)
    a2s = np.array([p["a2"] for p in parts], dtype=np.float32).reshape(-1, 3)
    cs = np.array([p["c"] for p in parts], dtype=np.float32).reshape(-1, 3)
    zmin = None
    out = {"basecolor": np.zeros((h, w, 3), np.float32), "roughness": np.zeros((h, w), np.float32),
           "metallic": np.zeros((h, w), np.float32), "normal": np.zeros((h, w, 3), np.float32),
           "emissive": np.zeros((h, w, 3), np.float32), "height": np.zeros((h, w), np.float32), "mask": mask,
           "opacity": np.ones((h, w), np.float32),
           "missing": missing}
    if used.any():
        zs = []
        for r0 in range(0, h, TILE):
            sel = used[r0:r0 + TILE]
            if sel.any():
                zs.append(float(interpolate(tri[r0:r0 + TILE][sel], bary[r0:r0 + TILE][sel],
                                            np.asarray(corner["P"])[..., 2:3]).min()))
        zmin = min(zs)
    edges = Edges(corner["P"], corner.get("N")) if used.any() else None

    def tile(r0):
        r1 = min(h, r0 + TILE)
        a0, a1_ = max(0, r0 - 1), min(h, r1 + 1)  # one row of halo for the slopes
        t, b = tri[a0:a1_], bary[a0:a1_]
        m = mask[a0:a1_]
        P = interpolate(t, b, corner["P"])
        col = np.zeros(t.shape + (3,), np.float32)
        rough = np.zeros(t.shape, np.float32)
        metal = np.zeros(t.shape, np.float32)
        hgt = np.zeros(t.shape, np.float32)
        emit = np.zeros(t.shape + (3,), np.float32)
        opac = np.ones(t.shape, np.float32)
        if maps.get("emission") is not None:
            emit[m] = maps["emission"][a0:a1_][m]
        base = maps.get("basecolor")
        col[m] = base[a0:a1_][m][:, :3] if base is not None else 0.8
        rough[m] = maps["roughness"][a0:a1_][m] if maps.get("roughness") is not None else 0.5
        metal[m] = maps["metallic"][a0:a1_][m] if maps.get("metallic") is not None else 0.0
        mt = mat_px[a0:a1_]
        if (m & (mt >= 0)).any():
            N = _unit(interpolate(t, b, corner["N"]))
            part = gather(t, face["part"], 0)
            ao = maps.get("ao")
            curv = maps.get("curvature")
            geo = np.full(t.shape + (3,), FAR, np.float32)
            on = m & (mt >= 0)
            geo[on] = edges.query(P[on], t[on])
            for i, pr in enumerate(presets):
                sel = m & (mt == i)
                if not sel.any():
                    continue
                pi = part[sel]
                tx = ((textures or {}).get(i) if isinstance(textures, dict) else
                      (textures[i] if textures and i < len(textures) else None))
                if tx is not None and tx.get("projected"):  # the baked colour, and the maps the import carried
                    tx = {"projected": True, "color": col[sel], "rough": rough[sel] if tx.get("rough") else None,
                          "metal": metal[sel] if tx.get("metal") else None}
                c, r, mm, hh, ee, aa = _material(pr, P[sel], N[sel], a1s[pi], a2s[pi], cs[pi],
                                             ao[a0:a1_][sel] if ao is not None else None,
                                             curv[a0:a1_][sel] if curv is not None else None, zmin, nyq, tx, geo[sel])
                col[sel], rough[sel], metal[sel], hgt[sel] = c, r, mm, hh
                emit[sel] = ee if ee is not None else 0.0
                if aa is not None:
                    opac[sel] = aa
        nb = maps.get("normal")
        base_n = (nb[a0:a1_][..., :3] * 2.0 - 1.0) if nb is not None else np.broadcast_to(
            np.array([0.0, 0.0, 1.0], np.float32), t.shape + (3,))
        nrm = rnm(base_n.astype(np.float32), height_normal(hgt, P, m, texel_m)) if hgt.any() else _unit(base_n)
        nrm = np.where(m[..., None], nrm * 0.5 + 0.5, np.asarray(FLAT, np.float32))
        k0, k1 = r0 - a0, r0 - a0 + (r1 - r0)
        out["basecolor"][r0:r1] = col[k0:k1]
        out["roughness"][r0:r1] = rough[k0:k1]
        out["metallic"][r0:r1] = metal[k0:k1]
        out["normal"][r0:r1] = nrm[k0:k1]
        out["emissive"][r0:r1] = emit[k0:k1]
        out["opacity"][r0:r1] = opac[k0:k1]
        relief = maps.get("height")
        out["height"][r0:r1] = np.where(m[k0:k1], hgt[k0:k1] + (relief[r0:r1] if relief is not None else 0.0), 0.0)

    starts = range(0, h, TILE)
    if THREADS > 1 and h > TILE:  # numpy releases the GIL in its loops: tiles in parallel, rows disjoint
        with ThreadPoolExecutor(THREADS) as ex:
            list(ex.map(tile, starts))
    else:
        for r0 in starts:
            tile(r0)
    return out


def components(vid):
    """Connected pieces of a triangle mesh (triangles sharing a vertex): vid (n, 3) vertex indices -> (n,) labels
    0..k-1 in order of first appearance of their lowest vertex."""
    vid = np.asarray(vid, dtype=np.int64)
    if not len(vid):
        return np.zeros(0, dtype=np.int64)
    lab = np.arange(int(vid.max()) + 1)
    while True:
        new = lab.copy()
        np.minimum.at(new, vid.ravel(), np.repeat(lab[vid].min(axis=1), 3))
        new = new[new]
        if np.array_equal(new, lab):
            break
        lab = new
    _u, out = np.unique(lab[vid[:, 0]], return_inverse=True)
    return out.ravel()


def frames(P, label):
    """Per piece (label) its axes and grain ring centre: [{'a1', 'a2', 'c'}] from the area-weighted spread of its
    triangle corners P (n, 3, 3). a1 is the longest axis, a2 the second; c lies below the piece's middle along the
    shortest axis (half the thickness plus 0.3 of the width), so the rings cut the wide face in arches (flat-sawn)."""
    P = np.asarray(P, dtype=np.float64)
    area = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=-1) + 1e-12
    out = []
    for k in range(int(label.max()) + 1 if len(label) else 0):
        sel = label == k
        pts = P[sel].reshape(-1, 3)
        w = np.repeat(area[sel], 3)
        mu = (pts * w[:, None]).sum(0) / w.sum()
        d = pts - mu
        _e, vec = np.linalg.eigh((d * w[:, None]).T @ d / w.sum())
        axes = []
        for i in (2, 1, 0):
            v = vec[:, i]
            axes.append(v if v[np.argmax(np.abs(v))] > 0 else -v)
        a1, a2, a3 = axes
        t3, t2 = pts @ a3, pts @ a2
        mid = mu + (0.5 * (t3.max() + t3.min()) - mu @ a3) * a3
        c = mid - (0.5 * float(np.ptp(t3)) + 0.3 * float(np.ptp(t2))) * a3
        out.append({"a1": tuple(a1.tolist()), "a2": tuple(a2.tolist()), "c": tuple(c.tolist())})
    return out
