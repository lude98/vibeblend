"""Composition and exposure checks as text, so the model rarely needs to look at an image.

frame_report(): projects the evaluated geometry (incl. geometry-nodes instances) into the camera
  -> which objects are in frame / cut off / outside / behind, how much of the frame the subject
     fills, centring and margins, plus actionable hints. Vertex / bounding-box precise; occlusion
     (which share of a subject other objects hide) is sampled with a bounded number of rays.
image_stats(): luminance mean / clipped / black share of rendered pixels -> exposure hints.
"""
import fnmatch
import os
import re
import time

import bpy
from mathutils import Vector

try:
    import numpy as np
except Exception:  # some Linux distro builds of Blender ship without numpy
    np = None

_GEOM = {"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME", "GREASEPENCIL"}
_MAX_VERTS = 60000
# occlusion: per subject, rays from the camera through the cells of a grid over its on-screen box
_OCC_GRID = 8      # at most 8x8 rays per object; the hidden share of those that meet it ~ its hidden area share
_OCC_RAYS = 1000   # per report (busy scenes: smaller grids); a ray costs ~5-20 us with a few dozen objects
_OCC_TIME = 0.03   # s; every object / instance in the scene makes each ray slower (10k instances: ~2 ms a ray)
_OCC_EPS = 0.002   # hits closer to the point than 0.2 % of its distance (+ 0.1 % of the typical size) are contact
# Report from half hidden: below that the object still reads in the shot, partial cover by foreground props is
# normal (often wanted) depth layering, and <= 64 rays only estimate the share to about +-10 %. From half on it is
# most likely a mistake: the camera behind a wall or below the floor, a prop inside a box.
_OCC_SHOW = 0.5
_OCC_FULL = 0.95  # "hidden" (not counted as seen): the rest is a sliver or contact points (standing on the floor)
_CLEAR_BSDF = {"ShaderNodeBsdfGlass", "ShaderNodeBsdfRefraction", "ShaderNodeBsdfTransparent"}


def _camera_frame(sc, cam):
    """Camera-space frame corners at depth d (as in bpy_extras.world_to_camera_view)."""
    fr = cam.data.view_frame(scene=sc)
    return fr[0], fr[1], fr[2], cam.data.type == "ORTHO"


def _project(points_world, sc, cam):
    """Nx3 world points -> list/array of (x, y, depth) with x,y in 0..1 frame coordinates."""
    inv = cam.matrix_world.normalized().inverted()
    f0, f1, f2, ortho = _camera_frame(sc, cam)
    d = -f2.z if not ortho else 1.0
    if np is not None and len(points_world) and not isinstance(points_world, list):
        P = np.asarray(points_world, dtype=np.float64)
        M = np.array(inv, dtype=np.float64)
        loc = P @ M[:3, :3].T + M[:3, 3]
        z = -loc[:, 2]
        if ortho:
            x = (loc[:, 0] - f2.x) / (f1.x - f2.x)
            y = (loc[:, 1] - f1.y) / (f0.y - f1.y)
        else:
            zz = np.where(np.abs(z) < 1e-9, 1e-9, z)
            x = (loc[:, 0] * d / zz - f2.x) / (f1.x - f2.x)
            y = (loc[:, 1] * d / zz - f1.y) / (f0.y - f1.y)
        return np.stack([x, y, z], axis=1)
    out = []
    for p in points_world:
        c = inv @ Vector(p)
        z = -c.z
        if ortho:
            x, y = (c.x - f2.x) / (f1.x - f2.x), (c.y - f1.y) / (f0.y - f1.y)
        else:
            zz = z if abs(z) > 1e-9 else 1e-9
            x, y = (c.x * d / zz - f2.x) / (f1.x - f2.x), (c.y * d / zz - f1.y) / (f0.y - f1.y)
        out.append((x, y, z))
    return out


def _bbox_world(ob_eval, mw=None):
    mw = mw if mw is not None else ob_eval.matrix_world
    return [tuple(mw @ Vector(c)) for c in ob_eval.bound_box]


def _object_points(ob, dg):
    """World-space points describing the evaluated object's silhouette extent."""
    ev = ob.evaluated_get(dg)
    if ob.type == "MESH" and np is not None:
        me = ev.data
        n = len(me.vertices)
        if 0 < n <= _MAX_VERTS:
            co = np.empty(n * 3, dtype=np.float64)
            me.vertices.foreach_get("co", co)
            co = co.reshape(n, 3)
            M = np.array(ev.matrix_world, dtype=np.float64)
            return co @ M[:3, :3].T + M[:3, 3]
    if ob.type in _GEOM:
        pts = _bbox_world(ev)
        return np.asarray(pts) if np is not None else pts
    return None


def _instance_points(dg, limit=20000):
    """Bounding boxes of geometry-nodes / particle instances, grouped by their parent object."""
    res = {}
    n = 0
    for inst in dg.object_instances:
        if not inst.is_instance or inst.parent is None:
            continue
        o = inst.object
        if o.type not in _GEOM:
            continue
        pts = _bbox_world(o, inst.matrix_world.copy())
        res.setdefault(inst.parent.original.name, []).extend(pts)
        n += 1
        if n >= limit:
            break
    return res


def _is_flat_and_large(dims, ref):
    mx = max(dims)
    return mx > 0 and min(dims) < mx * 0.02 and mx >= 2 * ref


def subject_objects(objs):
    """Drop background-like objects (ground planes, backdrops: flat and much larger than the rest)."""
    objs = list(objs)
    if len(objs) < 2:
        return objs
    dims = sorted(max(o.dimensions) for o in objs)
    ref = dims[(len(dims) - 1) // 2]  # lower median: with 2 objects the smaller one is the reference
    keep = [o for o in objs if not _is_flat_and_large(o.dimensions, ref)]
    return keep or objs


def _see_through(mat):
    """Glass, refraction, transparent BSDFs, transmission, alpha (cut-outs), volume only: the camera sees through."""
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        return False
    for n in nt.nodes:
        if n.bl_idname in _CLEAR_BSDF:
            return True
        if n.bl_idname == "ShaderNodeBsdfPrincipled":
            t, a = n.inputs.get("Transmission Weight"), n.inputs.get("Alpha")
            if t is not None and (t.is_linked or t.default_value >= 0.5) or \
                    a is not None and (a.is_linked or a.default_value <= 0.5):
                return True
        elif n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output:
            if not n.inputs["Surface"].is_linked and n.inputs["Volume"].is_linked:
                return True
    return False


def _samples(pts, pr, g, clip):
    """Up to g*g (world point, depth) spread over the object's in-frame area: per cell of a g x g grid over its
    on-screen box the point nearest to the camera (so rays end on the side the camera sees)."""
    if np is not None and not isinstance(pr, list):
        idx = np.flatnonzero((pr[:, 0] >= 0) & (pr[:, 0] <= 1) & (pr[:, 1] >= 0) & (pr[:, 1] <= 1) & (pr[:, 2] > clip))
        idx = idx[::max(1, -(-len(idx) // 256))]
        P, Q = np.asarray(pts)[idx].tolist(), pr[idx].tolist()
    else:
        idx = [i for i, q in enumerate(pr) if 0 <= q[0] <= 1 and 0 <= q[1] <= 1 and q[2] > clip]
        idx = idx[::max(1, -(-len(idx) // 256))]
        P, Q = [tuple(pts[i]) for i in idx], [pr[i] for i in idx]
    if not Q:
        return []
    x0, y0 = min(q[0] for q in Q), min(q[1] for q in Q)
    sx = g / max(max(q[0] for q in Q) - x0, 1e-9)
    sy = g / max(max(q[1] for q in Q) - y0, 1e-9)
    best = {}
    for p, q in zip(P, Q):
        c = (min(int((q[0] - x0) * sx), g - 1), min(int((q[1] - y0) * sy), g - 1))
        if c not in best or q[2] < best[c][1]:
            best[c] = (p, q[2])
    return list(best.values())


def _same_model(a, b):
    """One model: same parent hierarchy, or parts named alike (Robot_Arm, Robot_Head; as in the scene doctor).
    Copies (Box, Box.001) stay separate things."""
    while a.parent is not None:
        a = a.parent
    while b.parent is not None:
        b = b.parent
    if a == b:
        return True
    ba, bb = re.sub(r"\.\d{3,}$", "", a.name), re.sub(r"\.\d{3,}$", "", b.name)
    return ba != bb and len(os.path.commonprefix([ba, bb])) >= 4


def _occlusion(sc, dg, cam, cands, ref, inst):
    """name -> (hidden share, main occluder, its first hit (object, location, normal)) for partly hidden objects.

    cands: (object, world points, projected points, on-screen box x0 x1 y0 y1, on-screen area). Per object, rays
    run through the cell centres of a g x g grid (g <= _OCC_GRID) over its on-screen box; a ray that meets the
    object (Object.ray_cast) is hidden when the scene's first hit (scene.ray_cast, orthographic: from the camera
    plane) is another object clearly in front of that point, so the hidden share approximates the hidden share
    of its silhouette. Objects with instances, or that the grid barely meets, use rays to their vertices /
    bounding-box corners (nearest per cell) instead. The object itself, its instances, parts of the same model,
    objects hidden from the camera and see-through ones (glass, alpha, volume) hide nothing. Bounded by
    _OCC_RAYS and _OCC_TIME (largest objects first); in very heavy scenes the check is skipped."""
    mw = cam.matrix_world.normalized()
    eye, rot = mw.translation.copy(), mw.to_3x3()
    fwd = (rot @ Vector((0.0, 0.0, -1.0))).normalized()
    f0, f1, f2, ortho = _camera_frame(sc, cam)
    clip, step = cam.data.clip_start, 1e-4 * ref
    clear = {}

    def passes(ob):
        if ob.name not in clear:
            mats = [s.material for s in ob.material_slots]
            clear[ob.name] = (ob.hide_render or not getattr(ob, "visible_camera", True) or ob.type == "VOLUME"
                              or (bool(mats) and all(m is not None and _see_through(m) for m in mats)))
        return clear[ob.name]

    def blocker(org, d, t0, t):
        """First object hit along the ray before the point at distance t (from the clip plane at t0 on)."""
        p, lim = org + d * t0, t - t0 - _OCC_EPS * t - 1e-3 * ref
        for _ in range(6):  # step through objects that hide nothing (glass, hidden from the camera)
            if lim <= 0:
                return None
            ok, loc, nor, _i, ob, _m = sc.ray_cast(dg, p, d, distance=lim)
            if not ok or ob is None:
                return None
            if not passes(ob):
                return ob, loc, nor
            k = (loc - p).length + step
            p, lim = p + d * k, lim - k
        return None

    def grid_rays(o, box, g):
        x0, x1, y0, y1 = max(box[0], 0.0), min(box[1], 1.0), max(box[2], 0.0), min(box[3], 1.0)
        m = o.matrix_world
        inv = m.inverted()
        inv3 = inv.to_3x3()
        out = []
        for i in range(g):
            x = f2.x + (x0 + (i + 0.5) * (x1 - x0) / g) * (f1.x - f2.x)
            for j in range(g):
                y = f1.y + (y0 + (j + 0.5) * (y1 - y0) / g) * (f0.y - f1.y)
                if ortho:
                    org, d, t0 = mw @ Vector((x, y, 0.0)), fwd, clip
                else:
                    d = (rot @ Vector((x, y, f2.z))).normalized()
                    org, t0 = eye, clip / max(d.dot(fwd), 1e-6)
                ok, loc, nor, _i = o.ray_cast(inv @ org, inv3 @ d, depsgraph=dg)
                if ok:
                    t = (m @ loc - org).dot(d)
                    if t > t0:
                        out.append((org, d, t0, t, (inv3.transposed() @ nor).normalized()))
        return out

    def touching(ob, rays):
        """Rays whose point lies on a face of ob turned back to back with the object's face (a box standing on the
        floor, seen from below): hidden too. Within the contact tolerance the scene ray can't tell them apart."""
        try:
            m = ob.matrix_world
            inv = m.inverted()
            inv3 = inv.to_3x3()
            n = 0
            for org, d, _t0, t, ns in rays:
                tol = _OCC_EPS * t + 1e-3 * ref
                s = org + d * (t - tol)
                ok, loc, nor, _i = ob.ray_cast(inv @ s, inv3 @ d, depsgraph=dg)
                if ok and (m @ loc - s).dot(d) <= 2 * tol and (inv3.transposed() @ nor).dot(ns) < -0.5:
                    n += 1
            return n
        except Exception:  # no mesh to cast against
            return 0

    def vertex_rays(pts, pr, g):
        out = []
        for p, z in _samples(pts, pr, g, clip):
            p = Vector(p)
            if ortho:
                out.append((p - fwd * z, fwd, clip, z, None))
            elif (p - eye).length > 1e-9:
                t = (p - eye).length
                out.append((eye, (p - eye) / t, clip * t / z, t, None))
        return out

    t0, ts = time.perf_counter(), []
    for _ in range(2):  # time two rays: the budget gives the grid size
        t1 = time.perf_counter()
        sc.ray_cast(dg, eye + fwd * clip, fwd)
        ts.append(time.perf_counter() - t1)
    n = min(_OCC_RAYS, int(_OCC_TIME / max(min(ts), 1e-6)))
    if n < 16:
        return {}
    g = max(3, min(_OCC_GRID, int((n // len(cands)) ** 0.5)))
    out = {}
    for o, pts, pr, box, _area in sorted(cands, key=lambda c: -c[4]):
        if time.perf_counter() - t0 > _OCC_TIME:
            break
        rays = []
        if o.name not in inst:
            try:
                rays = grid_rays(o, box, g)
            except Exception:  # nothing to cast against (point cloud, volume, empty curve)
                pass
        if len(rays) < 4:
            rays = vertex_rays(pts, pr, g)
        hid, first, kin, seen = {}, {}, {}, []
        for r in rays:
            h = blocker(*r[:4])
            if h is not None:
                k = h[0].name
                if k not in kin:
                    kin[k] = h[0] == o or _same_model(o, h[0])
                if not kin[k]:
                    hid[k] = hid.get(k, 0) + 1
                    first.setdefault(k, h)
                    continue
            if r[4] is not None:
                seen.append(r)
        if hid:
            main = max(hid, key=hid.get)
            hid[main] += touching(first[main][0], seen)
            out[o.name] = (sum(hid.values()) / len(rays), main, first[main])
    return out


def _occlusion_lines(occ, back, cam, hints):
    """'Lamp: 80% hidden behind Wall' lines for objects at least _OCC_SHOW hidden; adds a fix per occluder to hints."""
    shown = sorted(((v[0], k, v[1]) for k, v in occ.items() if v[0] >= _OCC_SHOW), key=lambda t: (-t[0], t[1]))
    full, by, part = {}, {}, []
    for f, k, o in shown:
        by.setdefault(o, []).append(k)
        if f >= _OCC_FULL:
            full.setdefault(o, []).append(k)
        else:
            part.append(([k], f"{k}: {round(f * 100)}% hidden behind {o}"))
    rows = [(ns, ", ".join(sorted(ns)[:6]) + (f" +{len(ns) - 6}" if len(ns) > 6 else "") + f": hidden behind {o}")
            for o, ns in full.items()] + part
    lines = [t for _ns, t in rows[:3]]
    if len(rows) > 3:
        lines.append(f"+{sum(len(ns) for ns, _t in rows[3:])} more mostly hidden")
    for o, ns in sorted(by.items(), key=lambda t: -len(t[1]))[:2]:
        _ob, loc, nor = occ[ns[0]][2]
        if o in back and abs(nor.z) > 0.7 and cam.matrix_world.translation.z < loc.z:
            hints.append(f"camera is below {o} -> raise it above {o}")
        else:
            hints.append(f"{o} hides {', '.join(ns[:3])}{' +' + str(len(ns) - 3) if len(ns) > 3 else ''} -> move the "
                         f"camera{'' if o in back else ' or ' + o}, or vb.obj('{o}').visible_camera = False")
    return lines


def frame_report(camera=None, subject=None):
    """Text report of what the camera sees. subject: names/globs (default: all non-background objects)."""
    sc = bpy.context.scene
    cam = bpy.data.objects.get(camera) if isinstance(camera, str) else (camera or sc.camera)
    if cam is None or cam.type != "CAMERA":
        return "frame: no camera (vb.camera(loc, target) or view='persp')"
    dg = bpy.context.evaluated_depsgraph_get()
    inst = _instance_points(dg)
    objs = [o for o in sc.objects if o.type in _GEOM and o.visible_get() and o != cam]
    dims = sorted(max(o.dimensions) for o in objs) or [1.0]
    ref = dims[(len(dims) - 1) // 2]  # lower median: with 2 objects the smaller one is the reference
    want = None
    if subject:
        pats = [subject] if isinstance(subject, str) else [getattr(s, "name", s) for s in subject]
        want = {o.name for o in objs if any(fnmatch.fnmatchcase(o.name, p) for p in pats)}
    rows, cands, back = [], [], set()  # back: ground planes, backdrops, objects filling the frame
    for o in objs:
        pts = _object_points(o, dg)
        extra = inst.get(o.name)
        if extra:
            if np is not None:
                e = np.asarray(extra)
                pts = e if pts is None or len(pts) == 0 else np.vstack([pts, e])
            else:
                pts = (list(pts) if pts is not None else []) + extra
        if pts is None or len(pts) == 0:
            continue
        pr = _project(pts, sc, cam)
        if np is not None and not isinstance(pr, list):
            front = pr[pr[:, 2] > cam.data.clip_start]
            n_all, n_front = len(pr), len(front)
            if n_front:
                x0, x1 = float(front[:, 0].min()), float(front[:, 0].max())
                y0, y1 = float(front[:, 1].min()), float(front[:, 1].max())
                dist = float(front[:, 2].min())
        else:
            front = [p for p in pr if p[2] > cam.data.clip_start]
            n_all, n_front = len(pr), len(front)
            if n_front:
                x0, x1 = min(p[0] for p in front), max(p[0] for p in front)
                y0, y1 = min(p[1] for p in front), max(p[1] for p in front)
                dist = min(p[2] for p in front)
        if not n_front:
            rows.append((o.name, "behind", None, None, False))
            continue
        rect = (x0, x1, y0, y1)
        inside = x1 > 0 and x0 < 1 and y1 > 0 and y0 < 1
        if not inside:
            state = "out"
        else:
            cut = [e for e, c in (("left", x0 < -0.001), ("right", x1 > 1.001), ("bottom", y0 < -0.001), ("top", y1 > 1.001)) if c]
            if n_front < n_all:
                cut.append("behind cam")
            state = "cut:" + "/".join(cut) if cut else "in"
        cover = max(0.0, min(x1, 1) - max(x0, 0)) * max(0.0, min(y1, 1) - max(y0, 0))
        bg = inside and (cover > 0.9 or _is_flat_and_large(o.dimensions, ref))
        if bg:
            back.add(o.name)
        if want is not None:
            bg = o.name not in want
        if not bg and inside:
            cands.append((o, pts, pr, rect, cover))
        rows.append((o.name, state, rect, dist, bg))
    if not rows:
        return f"frame '{cam.name}': nothing visible to frame"
    occ = _occlusion(sc, dg, cam, cands, ref, inst) if cands else {}
    gone = {k for k, v in occ.items() if v[0] >= _OCC_FULL}  # not seen, so no subject either
    rows = [(x[0], "hidden") + x[2:] if x[0] in gone else x for x in rows]

    lens = f"{cam.data.lens:.0f}mm" if cam.data.type != "ORTHO" else f"ortho {cam.data.ortho_scale:.2g}"
    r = sc.render
    head = f"frame '{cam.name}' {lens} {r.resolution_x}x{r.resolution_y}"
    ins = [x for x in rows if x[1] == "in"]
    cuts = [x for x in rows if x[1].startswith("cut")]
    outs = [x for x in rows if x[1] in ("out", "behind")]
    lines = [f"{head}: {len(ins)} in, {len(cuts)} cut, " + (f"{len(gone)} hidden, " if gone else "")
             + f"{len(outs)} out of view"]
    subj = [x for x in rows if not x[4] and x[1] not in ("out", "behind", "hidden")]
    hints = []
    if subj:
        sx0 = max(0.0, min(x[2][0] for x in subj))
        sx1 = min(1.0, max(x[2][1] for x in subj))
        sy0 = max(0.0, min(x[2][2] for x in subj))
        sy1 = min(1.0, max(x[2][3] for x in subj))
        w, h = sx1 - sx0, sy1 - sy0
        cx, cy = (sx0 + sx1) / 2, (sy0 + sy1) / 2
        fill = w * h
        lines.append(f"subject x{sx0:.2f}-{sx1:.2f} y{sy0:.2f}-{sy1:.2f} (y up): fills {fill * 100:.0f}% "
                     f"(w{w * 100:.0f}% h{h * 100:.0f}%) center({cx:.2f},{cy:.2f}) margins L{sx0:.2f} R{1 - sx1:.2f} B{sy0:.2f} T{1 - sy1:.2f}")
        if max(w, h) < 0.35:
            hints.append("subject is small in frame: move the camera closer, raise lens, or vb.frame_camera()")
        if abs(cx - 0.5) > 0.2 or abs(cy - 0.5) > 0.2:
            hints.append("subject is off-centre (fine if intended, e.g. rule of thirds)")
        scut = [x for x in subj if x[1].startswith("cut")]
        if scut:
            hints.append("subject cut off: " + ", ".join(f"{x[0]}({x[1][4:]})" for x in scut[:6]) + " -> vb.frame_camera(margin=1.2) or move the camera back")
        near = min(subj, key=lambda x: x[3])
        lines.append(f"nearest {near[0]} {near[3]:.2f}m from camera")
    elif not gone:
        hints.append("no subject in view (only background objects): aim the camera with vb.look_at(cam, target)")
    lines += _occlusion_lines(occ, back, cam, hints)
    if outs:
        lines.append("outside: " + ", ".join(f"{x[0]}" + ("(behind)" if x[1] == "behind" else "") for x in outs[:10])
                     + (f" +{len(outs) - 10}" if len(outs) > 10 else ""))
    others = [x for x in cuts if x[4]]
    if others:
        lines.append(("other objects cut: " if want is not None else "background (cut/fills frame): ") + ", ".join(x[0] for x in others[:8]))
    for hnt in hints:
        lines.append("hint: " + hnt)
    return "\n".join(lines)


def image_stats(px, w, h):
    """Exposure summary from flat RGBA float pixels (display-referred, 0..1)."""
    if np is not None:
        a = np.asarray(px, dtype=np.float32).reshape(-1, 4)[:, :3]
    else:
        step = max(1, (w * h) // 20000)
        a = [px[i * 4:i * 4 + 3] for i in range(0, w * h, step)]
    if np is not None:
        lum = a @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        mean = float(lum.mean())
        clip = float((a.max(axis=1) >= 0.995).mean())
        black = float((lum <= 0.01).mean())
    else:
        lum = [0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2] for p in a]
        mean = sum(lum) / max(1, len(lum))
        clip = sum(1 for p in a if max(p) >= 0.995) / max(1, len(a))
        black = sum(1 for v in lum if v <= 0.01) / max(1, len(lum))
    verdict = "ok"
    if mean < 0.12:
        verdict = "dark (raise light energy / world strength / exposure)"
    elif mean > 0.8 or clip > 0.2:
        verdict = "overexposed (lower light energy / exposure)"
    elif clip > 0.05:
        verdict = "some clipped highlights"
    return f"exposure: mean {mean:.2f} clipped {clip * 100:.1f}% black {black * 100:.1f}% -> {verdict}"


def image_stats_file(path):
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = img.size
        if np is not None:
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
        else:
            px = [0.0] * (w * h * 4)
            img.pixels.foreach_get(px)
    finally:
        bpy.data.images.remove(img)
    return image_stats(px, w, h)
