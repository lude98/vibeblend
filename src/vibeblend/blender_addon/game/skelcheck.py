"""Pose arithmetic for jointed props (13.1), free of bpy and numpy: sampling times and pose motion.

Matrices are flat row-major lists of 16 floats. A pose is compared as pose * rest^-1 (the motion in armature space),
so a bone at rest is the identity wherever its rest matrix sits."""
import math


def _mul(a, b):
    return [sum(a[4 * i + k] * b[4 * k + j] for k in range(4)) for i in range(4) for j in range(4)]


def _rigid_inverse(m):
    """Inverse of a rigid matrix (rotation + translation): R^T and -R^T t."""
    r = [[m[4 * i + j] for j in range(3)] for i in range(3)]
    t = [m[3], m[7], m[11]]
    out = []
    for i in range(3):
        row = [r[j][i] for j in range(3)]
        out += row + [-sum(row[j] * t[j] for j in range(3))]
    return out + [0.0, 0.0, 0.0, 1.0]


def sample_times(frames, fps):
    """Times (seconds from the first frame, 4 places, as strings) the clip is sampled at: start, the integer middle
    frame (s + e) // 2 and the end. Duplicates drop out (a clip of two frames has two samples)."""
    s, e = int(frames[0]), int(frames[1])
    out = []
    for f in (s, (s + e) // 2, e):
        t = f"{(f - s) / float(fps):.4f}"
        if t not in out:
            out.append(t)
    return out


def frame_of(key, start, fps):
    """Frame (float) of a sample time key."""
    return start + float(key) * float(fps)


def motion(pose, rest):
    """pose * rest^-1 of two flat 4x4 matrices; rest is rigid."""
    return _mul(pose, _rigid_inverse(rest))


def turn_deg(a, b):
    """Angle (degrees) of the rotation that takes motion a to motion b (a^-1 * b)."""
    r = _mul(_rigid_inverse(a), b)
    c = max(-1.0, min(1.0, (r[0] + r[5] + r[10] - 1.0) / 2.0))
    return math.degrees(math.acos(c))


HEAD_TOL_M = 0.001   # bone head (translation of the rest matrix)
POSE_TOL_M = 0.001   # translation of a sampled motion
POSE_DEG = 0.5       # rotation of a sampled motion
SCALE_TOL = 0.01     # column norms of the root's rest matrix
FRAME_TOL = 1.0      # clip length, in frames


def _col_norm(m, j):
    return math.sqrt(sum(m[4 * i + j] ** 2 for i in range(3)))


def match_clip(action, names):
    """The expected clip name an imported action stands for: exact, else the LONGEST name it starts with (Crate_Open_Fast
    is not Crate_Open), else one that ends it after an importer's 'Armature|' prefix. None when nothing fits."""
    if action in names:
        return action
    pre = [n for n in names if action.startswith(n)]
    if pre:
        return max(pre, key=len)
    suf = [n for n in names if action.endswith("|" + n)]
    return max(suf, key=len) if suf else None


def _find_clip(clips, name, others=()):
    """The reader's clip for an exported action name, by match_clip's rules: exact, else the closest one an importer
    extended ('.001', 'Armature|' prefix; shortest such name). One that match_clip hands to another expected clip
    (Crate_Open_Fast, Crate_Open_Fast.001 for Crate_Open) is never borrowed."""
    if name in clips:
        return clips[name]
    names = [name, *others]
    ext = [k for k in clips if match_clip(k, names) == name]
    return clips[min(ext, key=lambda k: (len(k), k))] if ext else None


def compare(skel, clips, got, scale=True, loop=True):
    """Findings (English lines, [] when equal) between the expected rig (skel: root, bones{parent, rest}), the expected
    clips (name, length, loop, samples) and what a reader found (got: bones, clips; matrices in armature space,
    samples as motions pose * rest^-1). scale=False skips the unit/scale check, loop=False the loop flag (None in got
    means unknown and is never compared)."""
    out = []
    bones, gb = skel["bones"], got["bones"]
    root = skel["root"]
    extra = None
    gparent = gb.get(root, {}).get("parent")
    if root in gb and gparent is not None and gparent in gb and gb[gparent].get("parent") is None and gparent not in bones:
        extra = gparent
        out.append(f"extra root bone '{extra}' above '{root}'")
    for n, b in bones.items():
        g = gb.get(n)
        if g is None:
            out.append(f"bone {n}: missing")
            continue
        want = b["parent"]
        if g["parent"] != want and not (n == root and extra is not None):
            out.append(f"bone {n}: parent {g['parent']}, expected {want}")
    for n in gb:
        if n not in bones and n != extra:
            out.append(f"bone {n}: not in the export")
    for n, b in bones.items():
        g = gb.get(n)
        if g is None:
            continue
        d = math.sqrt(sum((g["rest"][k] - b["rest"][k]) ** 2 for k in (3, 7, 11)))
        if d > HEAD_TOL_M:
            out.append(f"bone {n}: rest head {d:.3f} m off")
    if scale and root in gb:
        s = max(_col_norm(gb[root]["rest"], j) for j in range(3))
        if abs(s - 1.0) > SCALE_TOL:
            out.append(f"bone {root}: scale {s:.0f}, expected 1")
    for c, want in clips.items():
        g = _find_clip(got.get("clips", {}), want["name"], [w["name"] for w in clips.values() if w is not want])
        if g is None:
            out.append(f"clip {c}: missing")
            continue
        tol = FRAME_TOL / float(want.get("fps") or 24.0)
        if abs(g["length"] - want["length"]) > tol:
            out.append(f"clip {c}: {g['length']:.3f} s, expected {want['length']:.3f} s")
        if loop and g.get("loop") is not None and bool(g["loop"]) != bool(want["loop"]):
            out.append(f"clip {c}: loop {'on' if g['loop'] else 'off'}, expected {'on' if want['loop'] else 'off'}")
        for t, bs in want["samples"].items():
            for n, m in bs.items():
                gm = g["samples"].get(t, {}).get(n)
                if gm is None:
                    if n in gb:  # a bone the file lacks is reported once, as missing
                        out.append(f"clip {c}: no pose for bone {n} at {t} s")
                    continue
                deg = turn_deg(m, gm)
                dist = math.sqrt(sum((gm[k] - m[k]) ** 2 for k in (3, 7, 11)))
                if deg > POSE_DEG or dist > POSE_TOL_M:
                    out.append(f"clip {c} at {t} s: {n} off by {deg:.1f} deg, {dist:.3f} m")
    return out
