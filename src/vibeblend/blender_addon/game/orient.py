"""Up axis and front of an imported (AI) mesh, from the support plane, the centroid and mirror planes.

The rule: the file's up (+Z) stays unless another side stands clearly better (KEEP_MARGIN). A box has six flat
sides and must not flip because of that (the file's antipode is never a candidate: no automatic 180 degree turn, only up=): files that are already upright come out unchanged (R = identity,
aligned=False). The front is never turned automatically; a mirror plane perpendicular to it only gives a hint.

numpy only, no bpy: loadable by path. All thresholds are named constants (see "Schwellen und Eichung" in the plan).
"""
import numpy as np

# Each constant has a row in the plan's "Schwellen und Eichung"; change only within x2 of the start value.
SAMPLES = 20000        # area-weighted surface samples; the first 2000 feed the mirror test (row SAMPLES)
ROBUST_Q = 0.001       # quantile box: specks outside it move neither size nor pivot (row ROBUST_Q, Task 3)
ALIGN_DEG = 5.0        # tilt of the distinct axis within this of a file axis: keep the file axes (row ALIGN_DEG)
EIG_TIE = 0.05         # two principal values this close (relative) tie: the yaw about the third is arbitrary;
                       # calibrated on the square pyramid, lamp, cylinders and chair (Task 2): no yaw spin
BASE_DEG = 10.0        # support face: normal within this of -up ... (row BASE_DEG, BASE_BAND)
BASE_BAND = 0.01       # ... and within this share of the height above the bottom
LOW_W = 0.5            # weight of the low centroid; a lamp upside down loses by >= 0.3 (row LOW_W)
KEEP_MARGIN = 0.3      # the file's up stays unless another side scores this much higher (row KEEP_MARGIN)
ORIENT_MARGIN = 0.15   # candidates this close to the chosen one are a tie (row ORIENT_MARGIN)
SYM_TOL = 0.02         # mirror residual as a share of the bounding-box diagonal (row SYM_TOL)
ANTIPODE_Z = 0.7       # a candidate whose file direction has z <= -this is the file's antipode: no candidate (Task 11)
MIRROR_N = 2000        # samples used for the mirror test

AXES = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
_MSG = "%s must be 'auto' or one of +X -X +Y -Y +Z -Z"


def axis(name):
    """Unit vector of a signed axis name such as '+Z'."""
    if name not in AXES:
        raise ValueError("axis must be one of +X -X +Y -Y +Z -Z")
    v = np.zeros(3)
    v["XYZ".index(name[1])] = 1.0 if name[0] == "+" else -1.0
    return v


def name_of(v):
    """Name of the signed axis nearest to the vector v."""
    v = np.asarray(v, float)
    i = int(np.argmax(np.abs(v)))
    return ("+" if v[i] >= 0 else "-") + "XYZ"[i]


def samples(tri, k=SAMPLES, seed=0):
    """Area-weighted surface samples of tri (n, 3, 3) -> (pts (k, 3), unit face normals (k, 3), total area)."""
    tri = np.asarray(tri, float)
    c = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    a = np.linalg.norm(c, axis=1) / 2.0
    total = float(a.sum())
    if not total > 0.0:
        raise ValueError("mesh has no area")
    rng = np.random.default_rng(seed)
    cum = np.cumsum(a)
    idx = np.minimum(np.searchsorted(cum, rng.random(k) * cum[-1], side="right"), len(a) - 1)
    r1, r2 = np.sqrt(rng.random(k)), rng.random(k)
    w0, w1, w2 = 1.0 - r1, r1 * (1.0 - r2), r1 * r2
    t = tri[idx]
    pts = w0[:, None] * t[:, 0] + w1[:, None] * t[:, 1] + w2[:, None] * t[:, 2]
    n = c[idx] / np.maximum(np.linalg.norm(c[idx], axis=1, keepdims=True), 1e-30)
    return pts, n, total


def extents(pts):
    """Robust box of the points: the ROBUST_Q and 1 - ROBUST_Q quantiles per axis -> (lo (3,), hi (3,))."""
    q = np.quantile(pts, [ROBUST_Q, 1.0 - ROBUST_Q], axis=0)
    return q[0], q[1]


def _rotation_to_z(d):
    """Minimal rotation taking the unit vector d to +Z (for -Z: 180 degrees about Y)."""
    z = np.array([0.0, 0.0, 1.0])
    c = float(d @ z)
    if c > 1.0 - 1e-12:
        return np.eye(3)
    if c < -1.0 + 1e-12:
        return np.diag([-1.0, 1.0, -1.0])
    v = np.cross(d, z)
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + k + k @ k / (1.0 + c)


def _pca_frame(pts):
    """Rows = box axes in file coordinates (det +1), spun to the smallest box when two values tie."""
    ev, E = np.linalg.eigh(np.cov((pts - pts.mean(0)).T))
    if np.linalg.det(E) < 0:
        E[:, 2] = -E[:, 2]
    top = max(ev[2], 1e-30)
    t01, t12 = (ev[1] - ev[0]) <= EIG_TIE * top, (ev[2] - ev[1]) <= EIG_TIE * top
    if t01 and t12:                       # all three alike: the principal axes mean nothing
        return np.eye(3)
    if t01 or t12:
        # Two values tie: only the distinct axis means something, the yaw about it is arbitrary. Keep the file
        # axes about it (never spin to the smallest box: for round or square footprints that is sampling noise).
        e2 = E[:, 2 if t01 else 0]
        f = np.eye(3)[int(np.argmin(np.abs(e2)))]
        u = f - (f @ e2) * e2
        u /= np.linalg.norm(u)
        return np.stack([u, np.cross(e2, u), e2])
    return E.T


def _near_permutation(A):
    """True when the rotation A lies within ALIGN_DEG of a signed permutation of the axes."""
    P = np.zeros((3, 3))
    cols = np.argmax(np.abs(A), axis=1)
    if len(set(cols.tolist())) != 3:
        return False
    for r, c in enumerate(cols):
        P[r, c] = np.sign(A[r, cols[r]])
    if np.linalg.det(P) < 0:
        return False
    cosang = np.clip((np.trace(A @ P.T) - 1.0) / 2.0, -1.0, 1.0)
    return bool(np.degrees(np.arccos(cosang)) <= ALIGN_DEG)


def _residual(p, m, diag):
    """Mean nearest-neighbour distance of p reflected in the plane through the origin with normal m, over diag."""
    r = p - 2.0 * (p @ m)[:, None] * m[None, :]
    d2 = (r * r).sum(1)[:, None] + (p * p).sum(1)[None, :] - 2.0 * r @ p.T
    return float(np.sqrt(np.maximum(d2.min(axis=1), 0.0)).mean() / diag)


def _score(pts, nrm, area, A):
    """Candidate ups (+-box axes) of the frame A -> (candidates in the box frame, file axis names, scores, q)."""
    q, n = (pts - pts.mean(0)) @ A.T, nrm @ A.T
    lo, hi = extents(q)
    ext = hi - lo
    cos_base = np.cos(np.radians(BASE_DEG))
    cands, names, score = [], [], []
    for i in range(3):
        for sgn in (1.0, -1.0):
            d = np.zeros(3)
            d[i] = sgn
            h = q @ d
            mn, mx = (lo[i], hi[i]) if sgn > 0 else (-hi[i], -lo[i])
            height = max(mx - mn, 1e-30)
            # Sign-agnostic on purpose: AI meshes often have random winding, and a face lying flat on the bottom is a
            # support face whichever way it points. Trade-off: a face that is flat at the bottom but is the inside of
            # a hollow also counts; the bottom band is thin, so this only matters for open shells.
            base = ((h - mn) <= BASE_BAND * height) & (np.abs(n @ d) >= cos_base)
            foot = max(float(np.prod(np.delete(ext, i))), 1e-30)
            support = min(base.sum() * area / len(h) / foot, 1.0)
            lowness = 1.0 - (h.mean() - mn) / height
            cands.append(d)
            names.append(name_of(A.T @ d))
            score.append(support + LOW_W * lowness)
    return cands, names, np.array(score), q


def _best(sc, A, cands):
    """Index of the best candidate; among those within ORIENT_MARGIN of it, the one nearest the file's +Z (equal
    scores, e.g. a symmetric cylinder's two caps, must not be decided by an eigenvector sign)."""
    ok = [i for i in range(len(sc)) if float((A.T @ cands[i])[2]) > -ANTIPODE_Z]  # the file's antipode is no candidate
    top = max(sc[i] for i in ok)
    near = [i for i in ok if sc[i] >= top - ORIENT_MARGIN]
    return max(near, key=lambda i: (float((A.T @ cands[i])[2]), float(sc[i])))


def frame(tri, up="auto", front="auto"):
    """Rotation file -> normalized (up +Z, front -Y) plus what was decided. See the module docstring.

    The file axes are scored first; the tilted PCA frame only competes when the PCA axes are more than ALIGN_DEG off
    the file axes, and it must beat the file's +Z by KEEP_MARGIN to be used (a chair's principal axes mean nothing)."""
    for what, val in (("up", up), ("front", front)):
        if val != "auto" and val not in AXES:
            raise ValueError(_MSG % what)
    pts, nrm, area = samples(tri)
    P = _pca_frame(pts)
    tilted = not _near_permutation(P)
    I = np.eye(3)
    sets = [(I,) + _score(pts, nrm, area, I)]
    if tilted:
        sets.append((P,) + _score(pts, nrm, area, P))
    if up == "auto":
        keep = int(np.argmax([d[2] for d in sets[0][1]]))
        fi, ci = 0, keep
        if tilted:
            bi = _best(sets[1][3], sets[1][0], sets[1][1])
            if sets[1][3][bi] - sets[0][3][keep] > KEEP_MARGIN:
                fi, ci = 1, bi
        if not tilted:
            bi = _best(sets[0][3], sets[0][0], sets[0][1])
            if sets[0][3][bi] - sets[0][3][keep] > KEEP_MARGIN:
                ci = bi
    else:
        fi = 1 if tilted else 0
        want = axis(up)
        ci = int(np.argmax([(sets[fi][0].T @ d) @ want for d in sets[fi][1]]))
    A, cands, names, score, q = sets[fi]
    aligned = fi == 1
    cname = names[ci]
    scores = {}
    for nm, sc in zip(names, score):
        scores[nm] = max(scores.get(nm, -1e9), float(sc))
    ties = [] if up != "auto" else sorted({nm for nm, sc in zip(names, score)
                                           if nm != cname and sc >= score[ci] - ORIENT_MARGIN})
    Rup = _rotation_to_z(cands[ci])
    Ryaw = np.eye(3)
    if front != "auto":
        v = Rup @ A @ axis(front)
        if abs(v[2]) > 0.5:
            raise ValueError("front must be horizontal after up")
        th = -np.pi / 2 - np.arctan2(v[1], v[0])
        Ryaw = np.array([[np.cos(th), -np.sin(th), 0], [np.sin(th), np.cos(th), 0], [0, 0, 1.0]])
    R = Ryaw @ Rup @ A
    if not aligned:
        R = np.round(R)
    hint = None
    if front == "auto":
        lo, hi = extents(q)
        hint = _front_hint(q, A, Rup, ci // 2, np.linalg.norm(hi - lo))
    fvec = R.T @ np.array([0.0, -1.0, 0.0])
    return {"R": R.tolist(), "up": ("~" if aligned else "") + cname, "front": name_of(fvec), "ties": ties,
            "front_hint": hint, "aligned": aligned, "scores": scores}


def _front_hint(q, A, Rup, up_i, diag):
    """'+X|-X' when the only mirror planes are perpendicular to the front, else None."""
    p = (q - q.mean(0))[:MIRROR_N]
    planes = []
    for i in range(3):
        if i == up_i:
            continue
        m = np.zeros(3)
        m[i] = 1.0
        if _residual(p, m, diag) <= SYM_TOL:
            planes.append(i)
    if not planes:
        return None
    perp = []
    for i in planes:
        w = Rup @ np.eye(3)[i]            # plane normal in the normalized frame
        if abs(w[1]) < abs(w[0]):         # normal along X: the plane contains the front
            return None
        perp.append(i)
    other = [i for i in range(3) if i != up_i and i not in perp]
    if not other:
        return None
    nm = name_of(A.T @ np.eye(3)[other[0]])[1]
    return "+%s|-%s" % (nm, nm)
