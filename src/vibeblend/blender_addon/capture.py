"""Small, token-cheap images of the scene.

Image tokens ~= width*height/750, so defaults are small (512px long side, JPEG).
GUI: offscreen draw of the 3D viewport (no render engine, ~20 ms).
Headless: Workbench render (fast) with a temporary auto-framed camera; falls back to
Cycles CPU at very low samples when there is no GPU/EGL.
view: viewport | camera | persp | front | back | right | left | top | quad (2x2: persp front / right top)
shading: solid | material | id | render (id = flat colour per object + legend; render = scene engine)
"""
import base64
import math
import os
import tempfile
import time

import bpy
from mathutils import Matrix, Vector

from . import compat

_TMP = os.path.join(tempfile.gettempdir(), "vibeblend")
os.makedirs(_TMP, exist_ok=True)
NO_GPU = os.environ.get("VIBEBLEND_NO_GPU") == "1"
CLAY_RGB = (0.6, 0.6, 0.6)  # shading='clay' (the sheet's second row): one grey for every material

_DIRS = {
    "front": (Vector((0, -1, 0)), Vector((0, 0, 1))),
    "back": (Vector((0, 1, 0)), Vector((0, 0, 1))),
    "right": (Vector((1, 0, 0)), Vector((0, 0, 1))),
    "left": (Vector((-1, 0, 0)), Vector((0, 0, 1))),
    "top": (Vector((0, 0, 1)), Vector((0, 1, 0))),
    "bottom": (Vector((0, 0, -1)), Vector((0, -1, 0))),
    "persp": (Vector((1, -1, 0.75)).normalized(), Vector((0, 0, 1))),
    "persp_back": (Vector((-1, 1, 0.75)).normalized(), Vector((0, 0, 1))),
}


def resolve_targets(target):
    """'Name' | 'A,B' | 'Tree*' | 'selected' | object | list -> list of objects (None = whole scene)."""
    if not target:
        return None
    import fnmatch
    sc = bpy.context.scene
    if isinstance(target, bpy.types.Object):
        return [target]
    if isinstance(target, str):
        if target.strip().lower() in ("selected", "selection"):
            objs = [o for o in sc.objects if o.select_get()]
            if not objs:
                raise ValueError("nothing selected")
            return objs
        pats = [t.strip() for t in target.split(",") if t.strip()]
    else:
        pats = [getattr(t, "name", t) for t in target]
    objs = [o for o in sc.objects if any(fnmatch.fnmatchcase(o.name, p) for p in pats)]
    if not objs:
        import difflib
        close = difflib.get_close_matches(pats[0], sc.objects.keys(), 3, 0.5)
        raise ValueError(f"target {pats} not found" + (f"; did you mean {close}" if close else ""))
    return objs


def bounds_points(sc=None, objs=None):
    """World-space bounding-box corners of what a view should frame (default: scene minus ground planes)."""
    sc = sc or bpy.context.scene
    pts = []
    dg = bpy.context.evaluated_depsgraph_get()
    if objs is None:  # whole scene, minus ground planes / backdrops that would make the subject tiny
        from .frameinfo import subject_objects
        cand = [o for o in sc.objects if o.type not in ("LIGHT", "CAMERA") and o.visible_get()]
        geom = [o for o in cand if o.type != "EMPTY"]
        objs = subject_objects(geom) if geom else cand
    for o in objs:
        if not o.visible_get():
            continue
        if o.type == "EMPTY":
            pts.append(o.matrix_world.translation.copy())
            continue
        try:
            ev = o.evaluated_get(dg)
            mw = ev.matrix_world
            pts += [mw @ Vector(c) for c in ev.bound_box]
        except Exception:
            pass
    return pts


def scene_bounds(sc=None, objs=None):
    pts = bounds_points(sc, objs)
    if not pts:
        return Vector((0, 0, 0)), 2.0, Vector((1, 1, 1))
    mn = Vector(tuple(min(p[i] for p in pts) for i in range(3)))
    mx = Vector(tuple(max(p[i] for p in pts) for i in range(3)))
    c = (mn + mx) / 2
    size = mx - mn
    r = max(size.length / 2, 0.1)
    return c, r, size


def fit_view(pts, direction, up, vfov=None, aspect=16 / 9, margin=1.1):
    """Camera placement that tightly frames the points from `direction` (exact for the box corners,
    unlike a bounding sphere). Returns (center, dist) for perspective (vfov in radians) or
    (center, half_height) for orthographic (vfov=None)."""
    if not pts:
        return Vector((0, 0, 0)), 4.0
    m = _view_matrix(direction, up, Vector((0, 0, 0)), 1.0)
    x, y, z = (m.col[i].to_3d() for i in range(3))
    px = [p.dot(x) for p in pts]
    py = [p.dot(y) for p in pts]
    pz = [p.dot(z) for p in pts]
    cx, cy = (max(px) + min(px)) / 2, (max(py) + min(py)) / 2
    cz = (max(pz) + min(pz)) / 2
    center = x * cx + y * cy + z * cz
    hx = [abs(v - cx) for v in px]
    hy = [abs(v - cy) for v in py]
    if vfov is None:
        return center, max(max(hy), max(hx) / aspect, 0.05) * margin
    tv = math.tan(vfov / 2) / margin
    th = tv * aspect
    dist = max(max((pz[i] - cz) + hx[i] / th, (pz[i] - cz) + hy[i] / tv) for i in range(len(pts)))
    span = max(pz) - min(pz)
    return center, max(dist, span / 2 + 0.05, 0.1)


def _view_matrix(direction, up, center, dist):
    eye = center + direction * dist
    z = (eye - center).normalized()
    x = up.cross(z)
    if x.length < 1e-6:
        x = Vector((1, 0, 0))
    x.normalize()
    y = z.cross(x)
    rot = Matrix((x, y, z)).transposed().to_4x4()
    m = rot.copy()
    m.translation = eye
    return m  # camera world matrix


# ---------------------------------------------------------------- encode

def _save_pixels(pixels_float, w, h, path, quality=80):
    """Write RGBA float pixels (flat list/array, bottom-up) to JPEG/PNG via a temporary image."""
    img = bpy.data.images.new(".vb_cap", w, h, alpha=False)
    try:
        img.pixels.foreach_set(pixels_float)
        ext = os.path.splitext(path)[1].lower()
        img.file_format = "PNG" if ext == ".png" else "JPEG"
        img.filepath_raw = path
        try:
            img.save(filepath=path, quality=quality)
        except TypeError:
            img.save()
    finally:
        bpy.data.images.remove(img)
    return path


def _encode(path):
    with open(path, "rb") as f:
        data = f.read()
    mime = "image/png" if path.lower().endswith(".png") else "image/jpeg"
    return base64.b64encode(data).decode("ascii"), mime, len(data)


# ---------------------------------------------------------------- GUI path

def _gui_capture(view, w, h, shading, objs=None):
    global LAST
    LAST = None  # vb.pick only knows _render_view cameras; do not answer for an older view
    import gpu
    ovr = compat.view3d_override()
    if not ovr:
        raise RuntimeError("no 3D viewport")
    area, region, space = ovr["area"], ovr["region"], ovr["space_data"]
    sc = bpy.context.scene
    vl = bpy.context.view_layer
    rv3d = space.region_3d
    if view == "viewport":
        aspect = region.width / max(1, region.height)
        h = max(16, int(w / aspect))
        view_m = rv3d.view_matrix.copy()
        proj = rv3d.window_matrix.copy()
    elif view == "camera":
        cam = sc.camera
        if cam is None:
            raise RuntimeError("no scene camera")
        rx, ry = sc.render.resolution_x, sc.render.resolution_y
        h = max(16, int(w * ry / rx))
        view_m = cam.matrix_world.inverted()
        proj = cam.calc_matrix_camera(bpy.context.evaluated_depsgraph_get(), x=w, y=h)
    else:
        pts = bounds_points(sc, objs)
        _, r, _ = scene_bounds(sc, objs)
        d, up = _DIRS[view]
        if view in ("persp", "persp_back"):
            fov = math.radians(40)
            c, dist = fit_view(pts, d, up, fov, w / h)
            camm = _view_matrix(d, up, c, dist)
            view_m = camm.inverted()
            proj = _perspective(fov, w / h, dist * 0.01, dist * 10 + r * 4)
        else:
            c, s = fit_view(pts, d, up, None, w / h)
            camm = _view_matrix(d, up, c, r * 4)
            view_m = camm.inverted()
            asp = w / h
            proj = _ortho(-s * asp, s * asp, -s, s, 0.01, r * 10)
    old_shading = space.shading.type
    want = {"solid": "SOLID", "clay": "SOLID", "material": "MATERIAL", "render": "RENDERED",
            "wire": "WIREFRAME"}.get(shading, old_shading)
    old_colour = None
    try:
        if want != old_shading:
            space.shading.type = want
        if shading == "clay":  # Solid mode shows the material's viewport colour by default
            old_colour = (space.shading.color_type, tuple(space.shading.single_color))
            space.shading.color_type = "SINGLE"
            space.shading.single_color = CLAY_RGB
        off = gpu.types.GPUOffScreen(w, h)
        try:
            with off.bind():
                fb = gpu.state.active_framebuffer_get()
                fb.clear(color=(0.0, 0.0, 0.0, 1.0), depth=1.0)
                off.draw_view3d(sc, vl, space, region, view_m, proj, do_color_management=True)
                buf = fb.read_color(0, 0, w, h, 4, 0, "FLOAT")
            buf.dimensions = w * h * 4
            px = list(buf)
        finally:
            off.free()
    finally:
        if old_colour is not None:
            space.shading.color_type, space.shading.single_color = old_colour
        if want != old_shading:
            space.shading.type = old_shading
    return px, w, h


def _perspective(fov, aspect, near, far):
    f = 1.0 / math.tan(fov / 2)
    return Matrix(((f / aspect, 0, 0, 0), (0, f, 0, 0), (0, 0, (far + near) / (near - far), 2 * far * near / (near - far)), (0, 0, -1, 0)))


def _ortho(l, r, b, t, n, f):
    return Matrix(((2 / (r - l), 0, 0, -(r + l) / (r - l)), (0, 2 / (t - b), 0, -(t + b) / (t - b)),
                   (0, 0, -2 / (f - n), -(f + n) / (f - n)), (0, 0, 0, 1)))


# ---------------------------------------------------------------- headless path

def _clay_setup(sc, vl, override=True):
    """Temporary lighting for the no-OpenGL fallback: soft grey world + a sun (+ grey material override)."""
    world = bpy.data.worlds.new("vb_clay_world")
    try:
        world.use_nodes = True
    except Exception:
        pass
    bg = next((n for n in world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground"), None)
    if bg is not None:
        bg.inputs["Color"].default_value = (0.25, 0.25, 0.27, 1)
        bg.inputs["Strength"].default_value = 1.0
    sun_data = bpy.data.lights.new("vb_clay_sun", "SUN")
    sun_data.energy = 3.0
    sun_data.angle = math.radians(20)
    sun = bpy.data.objects.new("vb_clay_sun", sun_data)
    sun.rotation_euler = (math.radians(50), math.radians(10), math.radians(-35))
    sc.collection.objects.link(sun)
    mat = None
    saved = (sc.world, vl.material_override)
    hidden = []
    if override:  # solid-mode emulation ignores scene lights (like Blender's studio lighting) and renders faster
        hidden = [o for o in sc.objects if o.type == "LIGHT" and not o.hide_render and o is not sun]
        for o in hidden:
            o.hide_render = True
        mat = bpy.data.materials.new("vb_clay")
        try:
            mat.use_nodes = True
        except Exception:
            pass
        bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = CLAY_RGB + (1,)
            bsdf.inputs["Roughness"].default_value = 0.6
        vl.material_override = mat
    sc.world = world
    return saved, world, mat, sun, sun_data, hidden


def _clay_restore(sc, vl, clay):
    (old_world, old_override), world, mat, sun, sun_data, hidden = clay
    sc.world, vl.material_override = old_world, old_override
    for o in hidden:
        o.hide_render = False
    bpy.data.objects.remove(sun)
    bpy.data.lights.remove(sun_data)
    bpy.data.worlds.remove(world)
    if mat is not None:
        bpy.data.materials.remove(mat)


KEEP_TYPES = ("LIGHT", "CAMERA", "LIGHT_PROBE", "LIGHTPROBE", "SPEAKER")

LAST = None  # camera of the last _render_view: matrix, type, angle, ortho_scale, sensor_fit, w, h (+ legend); see vb.pick


def visible_geometry(sc, objs=None):
    """Visible objects that render geometry (no lights, cameras, empties); objs=None -> whole scene."""
    pool = sc.objects if objs is None else objs
    return [o for o in pool if o.visible_get() and o.type not in ("LIGHT", "CAMERA", "EMPTY")]


def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _id_setup(sc, objs, state):
    """Give every visible geometry object a flat, distinct temporary material (object-linked slots).
    Fills state = (slot_saves, added_data, mats, items) as it goes, so _id_restore can undo a partial run;
    items = [(object, '#hex')]."""
    import colorsys
    geom = sorted((o for o in visible_geometry(sc, objs) if getattr(o.data, "materials", None) is not None),
                  key=lambda o: o.name)
    saves, added, mats, items = state
    for i, o in enumerate(geom):
        rgb = colorsys.hsv_to_rgb((i * 0.618034) % 1, 0.75, 0.9)
        lin = tuple(_lin(c) for c in rgb) + (1.0,)
        mat = bpy.data.materials.new(f".vb_id_{i}")
        mat.diffuse_color = lin  # Workbench MATERIAL colour
        try:
            mat.use_nodes = True
            bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
            if bsdf is not None:
                bsdf.inputs["Base Color"].default_value = lin
                bsdf.inputs["Roughness"].default_value = 1.0
        except Exception:
            pass
        mats.append(mat)
        if not o.material_slots:
            o.data.materials.append(None)
            added.append(o.data)
        for slot in o.material_slots:
            link = slot.link
            slot.link = "DATA"
            dm = slot.material
            slot.link = "OBJECT"
            saves.append((slot, link, dm, slot.material))
            slot.material = mat
        items.append((o, "#%02x%02x%02x" % tuple(round(c * 255) for c in rgb)))


def _id_restore(state):
    saves, added, mats, _ = state
    for slot, link, dm, om in saves:  # both levels, then the original link
        try:
            slot.link = "DATA"
            slot.material = dm
            slot.link = "OBJECT"
            slot.material = om
            slot.link = link
        except Exception:
            pass
    for data in added:
        try:
            data.materials.clear()
        except Exception:
            pass
    for m in mats:
        try:
            bpy.data.materials.remove(m)
        except Exception:
            pass


def _id_legend(sc, cam, items, limit=12):
    """Lines '  Name #hex @(x%,y%)' (centre of the world bounding box, from the top left), largest on screen first."""
    from bpy_extras.object_utils import world_to_camera_view
    dg = bpy.context.evaluated_depsgraph_get()
    rows = []
    for o, hexc in items:
        try:
            ev = o.evaluated_get(dg)
            pts = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
        except Exception:
            continue
        uv = [world_to_camera_view(sc, cam, p) for p in pts]
        xs, ys = [p.x for p in uv], [p.y for p in uv]
        if max(xs) < 0 or min(xs) > 1 or max(ys) < 0 or min(ys) > 1:
            continue  # not in frame
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        area = (min(max(xs), 1) - max(min(xs), 0)) * (min(max(ys), 1) - max(min(ys), 0))
        rows.append((area, f"  {o.name} {hexc} @({round(cx * 100)}%,{round((1 - cy) * 100)}%)"))
    rows.sort(key=lambda r: -r[0])
    return [t for _, t in rows[:limit]]


def _isolate(sc, objs):
    """Render only objs (lights and cameras stay): -> [(object, previous hide_render)] for _unisolate."""
    keep = set(objs)
    changed = []
    for o in sc.objects:
        want = False if o in keep else (o.hide_render or o.type not in KEEP_TYPES)
        if o.hide_render != want:
            changed.append((o, o.hide_render))
            o.hide_render = want
    return changed


def _unisolate(changed):
    for o, was in changed:
        try:
            o.hide_render = was
        except ReferenceError:
            pass


def _sample_frames(sc, n):
    """round(linspace(frame_start, frame_end, n)), deduplicated, ascending."""
    a, b = sc.frame_start, sc.frame_end
    if n <= 1 or a == b:
        return [a]
    return sorted({int(round(a + (b - a) * i / (n - 1))) for i in range(n)})


def _animated_objects(sc, objs=None):
    """Visible objects with an action on themselves or on a parent (objs=None: whole scene)."""
    def moves(o):
        while o is not None:
            if o.animation_data and o.animation_data.action:
                return True
            o = o.parent
        return False
    return [o for o in (sc.objects if objs is None else objs)
            if o.type not in ("LIGHT", "CAMERA") and o.visible_get() and moves(o)]


def _motion_sample(sc, frames, objs, animated):
    """Visit every frame once: -> (union of bounds_points over the frames, {object name: [(frame, centre, min z,
    corners)]}). frame_current (and its subframe) is restored even on an exception."""
    saved = (sc.frame_current, sc.frame_subframe)
    union, rows = [], {o.name: [] for o in animated}
    try:
        for f in frames:
            sc.frame_set(f)
            union += bounds_points(sc, objs)
            dg = bpy.context.evaluated_depsgraph_get()
            for o in animated:
                ev = o.evaluated_get(dg)
                if o.type == "EMPTY":
                    pts = [ev.matrix_world.translation.copy()]
                else:
                    pts = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
                mn = Vector(tuple(min(p[i] for p in pts) for i in range(3)))
                mx = Vector(tuple(max(p[i] for p in pts) for i in range(3)))
                rows[o.name].append((f, (mn + mx) / 2, mn.z, pts))
    finally:
        sc.frame_set(saved[0], subframe=saved[1])
    return union, rows


def motion_report(sc, objs=None, limit=8, samples=12):
    """One line per animated object (centre first -> last frame, lowest z, flags); 'nothing animated' otherwise.
    'below z F at fN': the lowest bounding-box z dips under the lowest floor the scene doctor finds (world z 0 without
    one); 'leaves camera frame at fN' needs a scene camera."""
    frames = _sample_frames(sc, samples)
    animated = _animated_objects(sc, objs)
    span = f"{sc.frame_start}-{sc.frame_end}"
    if not animated:
        return f"frames: nothing animated in {span}"
    cam = sc.camera if sc.camera is not None and sc.camera.type == "CAMERA" else None
    from .doctor import floor_z
    floor = floor_z(sc, skip={o.name for o in animated})
    floor = 0.0 if floor is None else floor
    _, rows = _motion_sample(sc, frames, objs, animated[:limit])
    lines = [f"frames: {len(animated)} animated in {span}"]
    for o in animated[:limit]:
        r = rows[o.name]
        c0, c1 = r[0][1], r[-1][1]
        line = (f"{o.name}: centre ({c0.x:.2f},{c0.y:.2f},{c0.z:.2f}) -> ({c1.x:.2f},{c1.y:.2f},{c1.z:.2f}) m, "
                f"z min {min(x[2] for x in r):.2f}")
        if cam is not None:
            from .frameinfo import _project
            was_in = False
            for f, _, _, pts in r:
                pr = _project(pts, sc, cam)
                inside = any(p[2] > 0 and 0 <= p[0] <= 1 and 0 <= p[1] <= 1 for p in pr)
                if inside:
                    was_in = True
                elif was_in:
                    line += f", leaves camera frame at f{f}"
                    break
        low = next((f for f, _, mz, _ in r if mz < floor - 1e-4), None)
        if low is not None:
            line += f", below z {round(floor, 3) + 0.0:g} at f{low}"
        lines.append(line)
    if len(animated) > limit:
        lines.append(f"(+{len(animated) - limit} more animated objects)")
    return "\n".join(lines)


def _render_view(view, w, h, shading, path, objs=None, only=False, pts=None):
    """Render with a temporary camera (or the scene camera) and restore every setting afterwards. only=True renders
    just objs (plus lights): other objects in the same place (sources, LODs, a distractor) are hidden meanwhile.
    pts: world points to fit a temporary camera to, instead of the bounds of objs/the scene (fixed multi-frame view)."""
    sc = bpy.context.scene
    r = sc.render
    saved = {
        "engine": r.engine, "rx": r.resolution_x, "ry": r.resolution_y, "pct": r.resolution_percentage,
        "fp": r.filepath, "fmt": r.image_settings.file_format, "q": r.image_settings.quality,
        "cam": sc.camera, "film": r.film_transparent,
        "media": getattr(r.image_settings, "media_type", None), "cmode": r.image_settings.color_mode,
    }
    tmp_cam = None
    shad = None
    prev = None
    prev_samples = None
    prev_dn = None
    clay = None
    eng = None
    hidden = []
    idstate = ([], [], [], [])
    global LAST
    LAST = None  # a failed render never leaves a stale camera for vb.pick
    try:
        if only and objs:
            hidden = _isolate(sc, objs)
        if view != "camera":
            if pts is None:
                pts = bounds_points(sc, objs)
                _, rad, _ = scene_bounds(sc, objs)
            elif pts:
                rad = max(Vector(tuple(max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3))).length / 2, 0.1)
            else:
                rad = 1.0
            d, up = _DIRS.get(view, _DIRS["persp"])
            camd = bpy.data.cameras.new(".vb_cam")
            tmp_cam = bpy.data.objects.new(".vb_cam", camd)
            sc.collection.objects.link(tmp_cam)
            if view in ("persp", "persp_back"):
                camd.lens_unit = "FOV"
                camd.sensor_fit = "VERTICAL"  # same convention as the GUI path: 40 deg vertical FOV
                camd.angle = math.radians(40)
                c, dist = fit_view(pts, d, up, math.radians(40), w / h)
                tmp_cam.matrix_world = _view_matrix(d, up, c, dist)
                camd.clip_start, camd.clip_end = dist * 0.01, dist * 10 + rad * 4
            else:
                camd.type = "ORTHO"
                c, half = fit_view(pts, d, up, None, w / h)
                camd.ortho_scale = half * 2 * max(1.0, w / h)   # ortho_scale spans the larger side
                tmp_cam.matrix_world = _view_matrix(d, up, c, rad * 4)
                camd.clip_start, camd.clip_end = 0.01, rad * 10
            sc.camera = tmp_cam
        elif sc.camera is None:
            raise RuntimeError("no scene camera; use view='persp'")
        else:
            h = max(16, int(w * saved["ry"] / max(1, saved["rx"])))
        r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100
        cam = sc.camera
        if cam.type == "CAMERA":  # any object can be the scene camera: Blender renders through it, pick cannot
            cd = cam.data
            fit = cd.sensor_fit if cd.sensor_fit != "AUTO" else ("HORIZONTAL" if w >= h else "VERTICAL")
            # "angle" is the FOV of the fitted axis (cd.angle)
            LAST = {"matrix": cam.matrix_world.copy(), "type": "ORTHO" if cd.type == "ORTHO" else "PERSP",
                    "angle": cd.angle, "ortho_scale": cd.ortho_scale,
                    "sensor_fit": fit, "w": w, "h": h}
        if shading == "id":
            _id_setup(sc, objs, idstate)
            if LAST is not None:
                LAST["legend"] = _id_legend(sc, cam, idstate[3])
        if shading in ("solid", "clay", "material", "wire", "id") or shading is None:
            eng = "BLENDER_WORKBENCH"
        else:
            eng = saved["engine"]
        if NO_GPU and eng != "CYCLES":
            eng = "CYCLES"
        r.engine = eng
        if eng == "BLENDER_WORKBENCH":
            shad = sc.display.shading
            prev = (shad.light, shad.color_type, tuple(shad.single_color))
            shad.light = "STUDIO"
            # material: textures; clay: one grey; else the viewport colour (vb.mat sets it; id sets it per part)
            shad.color_type = {"material": "TEXTURE", "clay": "SINGLE"}.get(shading, "MATERIAL")
            if shading == "clay":
                shad.single_color = CLAY_RGB
        elif eng == "CYCLES":
            prev_samples = sc.cycles.samples
            sc.cycles.samples = 8 if NO_GPU else max(8, min(prev_samples, 32))
            # preview quality denoising: looks the same at these sizes, ~35% faster than HIGH/ACCURATE
            prev_dn = {k: getattr(sc.cycles, k) for k in ("denoising_quality", "denoising_prefilter") if hasattr(sc.cycles, k)}
            for k, v in (("denoising_quality", "FAST"), ("denoising_prefilter", "NONE")):
                if k in prev_dn:
                    setattr(sc.cycles, k, v)
            if NO_GPU and shading in ("solid", "clay", "wire", None):
                # no OpenGL: emulate solid mode with a clay render
                clay = _clay_setup(sc, bpy.context.view_layer)
            elif NO_GPU and shading == "id":
                clay = _clay_setup(sc, bpy.context.view_layer, override=False)
            elif NO_GPU and shading == "material" and not any(o.type == "LIGHT" and o.visible_get() for o in sc.objects):
                clay = _clay_setup(sc, bpy.context.view_layer, override=False)
        if saved["media"] is not None:
            r.image_settings.media_type = "IMAGE"
        r.image_settings.file_format = "JPEG"
        r.image_settings.color_mode = "RGB"
        r.image_settings.quality = 80
        r.film_transparent = False
        r.filepath = path
        bpy.ops.render.render(write_still=True)
    finally:
        _unisolate(hidden)
        _id_restore(idstate)
        if clay is not None:
            _clay_restore(sc, bpy.context.view_layer, clay)
        if shad is not None and prev is not None:
            shad.light, shad.color_type, shad.single_color = prev
        if prev_samples is not None:
            sc.cycles.samples = prev_samples
        for k, v in (prev_dn or {}).items():
            setattr(sc.cycles, k, v)
        r.engine = saved["engine"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = saved["rx"], saved["ry"], saved["pct"]
        r.filepath = saved["fp"]
        if saved["media"] is not None:
            try:
                r.image_settings.media_type = saved["media"]
            except Exception:
                pass
        try:
            r.image_settings.file_format = saved["fmt"]
            r.image_settings.color_mode = saved["cmode"]
        except Exception:
            pass
        r.image_settings.quality = saved["q"]
        r.film_transparent = saved["film"]
        sc.camera = saved["cam"]
        if tmp_cam is not None:
            camd = tmp_cam.data
            bpy.data.objects.remove(tmp_cam, do_unlink=True)
            bpy.data.cameras.remove(camd)
    return path, w, h


def _load_pixels(path):
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = img.size
        px = [0.0] * (w * h * 4)
        img.pixels.foreach_get(px)
    finally:
        bpy.data.images.remove(img)
    return px, w, h


def _compose(tiles, w, h, cols=2):
    """Grid of `cols` columns; tiles in reading order (left to right, top to bottom)."""
    rows = -(-len(tiles) // cols)
    W, H = w * cols, h * rows
    out = [0.0] * (W * H * 4)
    for idx, px in enumerate(tiles):
        col, row = idx % cols, idx // cols
        oy = (rows - 1 - row) * h  # images are bottom-up
        ox = col * w
        for y in range(h):
            src = y * w * 4
            dst = ((oy + y) * W + ox) * 4
            out[dst:dst + w * 4] = px[src:src + w * 4]
    return out, W, H


# ---------------------------------------------------------------- public

def view(view="auto", size=512, shading="solid", path=None, quality=80, target=None, mode="image"):
    """Returns dict(text, image(b64), mime, path).
    target: frame these objects (names/globs/'selected') instead of the whole scene.
    mode: 'image' (default; text adds exposure, and frame analysis for camera views) | 'text' (no image:
    camera frame analysis only, ~60 tokens, instant) | 'qa' (target = a finding id of the last vb.qa: marked
    256 px crop of its spot; target = '#Asset': the check sheet, 600 px; size and view are not used).
    shading='id' gives its legend, and vb.pick works, only after a single view (not quad, sheet or frames)."""
    global LAST
    from . import frameinfo
    t0 = time.time()
    if (mode or "image").lower() == "qa":
        from .game import qaview
        t = (target or "").strip()
        if not t:
            return {"text": "view mode='qa' needs target='<finding id>' or '#Asset'"}
        return qaview.crop(t) if ":" in t else qaview.sheet(t)
    view = (view or "auto").lower()
    nframes = 6
    if view == "frames" or view.startswith("frames:"):
        try:
            nframes = max(2, min(12, int(view.partition(":")[2] or 6)))
        except ValueError:
            return {"text": f"frames: bad view '{view}' (frames or frames:N, N 2-12)"}
        view = "frames"
        try:
            objs = resolve_targets(target)
        except ValueError:
            return {"text": f"frames: no object matches '{target}'"}
        sc0 = bpy.context.scene
        if not _animated_objects(sc0, objs):
            return {"text": f"frames: nothing animated in {sc0.frame_start}-{sc0.frame_end}"}
        if (mode or "image").lower() == "text":
            return {"text": motion_report(sc0, objs)}
        if not visible_geometry(sc0, objs):
            return {"text": "frames: no visible geometry" + (f" in '{target}'" if target else "")}
    elif view == "sheet":
        try:
            objs = resolve_targets(target)
        except ValueError:
            return {"text": f"sheet: no object matches '{target}'"}
        if not visible_geometry(bpy.context.scene, objs):
            return {"text": "sheet: no visible geometry" + (f" in '{target}'" if target else "")}
    else:
        objs = resolve_targets(target)
    if (mode or "image").lower() == "text":
        return {"text": frameinfo.frame_report(subject=[o.name for o in objs] if objs else None)}
    if shading == "id" and not visible_geometry(bpy.context.scene, objs):
        return {"text": "id: no visible geometry" + (f" in '{target}'" if target else "")}
    gui = compat.has_window() and compat.view3d_override() is not None
    if view == "auto":
        view = "viewport" if gui else ("camera" if bpy.context.scene.camera else "persp")
    if objs and view in ("viewport", "auto"):
        view = "persp"
    path = path or os.path.join(_TMP, f"view_{view}.jpg")
    size = max(64, min(int(size), 2048))
    px = None
    if view == "frames":
        sc = bpy.context.scene
        fl = _sample_frames(sc, nframes)
        cols = len(fl) if len(fl) <= 4 else -(-len(fl) // 2)
        tw = max(16, size // cols)
        th = tw * 3 // 4
        cam = sc.camera
        if cam is not None:
            th = max(16, int(tw * sc.render.resolution_y / max(1, sc.render.resolution_x)))
        union = None
        if cam is None:  # one fixed view over every sampled frame, so the motion is visible
            union, _ = _motion_sample(sc, fl, objs, [])
        saved_frame = (sc.frame_current, sc.frame_subframe)
        tiles = []
        try:
            for f in fl:
                sc.frame_set(f)
                p, _, _ = _render_view("camera" if cam is not None else "persp", tw, th, shading,
                                       os.path.join(_TMP, f"tile_frame_{f}.jpg"), objs, pts=union)
                tpx, w2, h2 = _load_pixels(p)
                if (w2, h2) != (tw, th):
                    raise RuntimeError("tile size mismatch")
                tiles.append(tpx)
        finally:
            sc.frame_set(saved_frame[0], subframe=saved_frame[1])
        px, W, H = _compose(tiles, tw, th, cols=cols)
        _save_pixels(px, W, H, path, quality)
        w, h = W, H
        note = "frames: " + " ".join(str(f) for f in fl) + (" (scene camera)" if cam is not None else " (persp)")
    elif view == "sheet":
        tw = max(16, int(size) // 4)
        th = tw * 3 // 4
        size = tw * 4
        tiles = []
        for shd in ("material", "clay"):  # top row colour, bottom row one grey
            for v in ("persp", "persp_back", "front", "top"):
                if gui:
                    try:
                        tpx, _, _ = _gui_capture(v, tw, th, shd, objs)
                        tiles.append(tpx)
                        continue
                    except Exception:
                        pass
                p, _, _ = _render_view(v, tw, th, shd, os.path.join(_TMP, f"tile_{v}_{shd}.jpg"), objs)
                tpx, w2, h2 = _load_pixels(p)
                if (w2, h2) != (tw, th):
                    raise RuntimeError("tile size mismatch")
                tiles.append(tpx)
        px, W, H = _compose(tiles, tw, th, cols=4)
        _save_pixels(px, W, H, path, quality)
        w, h = W, H
        note = ("sheet: row 1 material, row 2 clay; columns 3/4 front (+X-Y), 3/4 back (-X+Y), "
                "front (-Y), top (+Z)")
        shading = "solid"  # per-tile exposure stats are meaningless on the mixed sheet
    elif view == "quad":
        tw, th = size // 2, int(size // 2 * 0.75)
        tiles = []
        for v in ("persp", "front", "right", "top"):
            if gui and shading != "id":
                try:
                    tpx, _, _ = _gui_capture(v, tw, th, shading, objs)
                    tiles.append(tpx)
                    continue
                except Exception:
                    pass
            p, _, _ = _render_view(v, tw, th, shading, os.path.join(_TMP, f"tile_{v}.jpg"), objs)
            tpx, w2, h2 = _load_pixels(p)
            if (w2, h2) != (tw, th):
                raise RuntimeError("tile size mismatch")
            tiles.append(tpx)
        px, W, H = _compose(tiles, tw, th)
        _save_pixels(px, W, H, path, quality)
        w, h = W, H
        note = "quad: top-left persp, top-right front(-Y), bottom-left right(+X), bottom-right top(+Z)"
    else:
        note = view
        done = False
        if gui and shading != "id" and view in ("viewport", "camera", "persp", "front", "back", "right", "left", "top", "bottom"):
            try:
                h0 = int(size * 9 / 16)
                px, w, h = _gui_capture(view, size, h0, shading, objs)
                _save_pixels(px, w, h, path, quality)
                done = True
            except Exception as e:  # fall back to rendering
                note += f" (offscreen failed: {e}; rendered)"
                px = None
        if not done:
            if view == "viewport":
                view = "camera" if bpy.context.scene.camera else "persp"
            _, w, h = _render_view(view, size, int(size * 9 / 16), shading, path, objs)
    if view in ("frames", "sheet", "quad"):
        LAST = None  # one camera per tile: vb.pick and the id legend need a single view
    if objs:
        note += " target=" + ",".join(o.name for o in objs[:5]) + (f"+{len(objs) - 5}" if len(objs) > 5 else "")
    b64, mime, nbytes = _encode(path)
    text = f"{note} {w}x{h} ~{w * h // 750} img-tokens {time.time() - t0:.2f}s file:{path}"
    if shading in ("material", "render", "rendered"):  # solid/wire use studio lighting: exposure is meaningless
        try:
            text += "\n" + (frameinfo.image_stats(px, w, h) if px is not None else frameinfo.image_stats_file(path))
        except Exception:
            pass
    if shading == "id" and LAST and LAST.get("legend"):
        text += "\n" + "\n".join(LAST["legend"])
    if view == "camera":
        try:
            text += "\n" + frameinfo.frame_report()
        except Exception:
            pass
    return {"text": text, "image": b64, "mime": mime, "path": path}


def ui_screenshot(path=None, size=1024):
    """Whole Blender window (GUI only) - for debugging UI/panels."""
    if not compat.has_window():
        raise RuntimeError("no UI in background mode")
    path = path or os.path.join(_TMP, "ui.png")
    win = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=win, screen=win.screen):
        bpy.ops.screen.screenshot(filepath=path)
    px, w, h = _load_pixels(path)
    if w > size:
        # downscale by integer factor (nearest) to save tokens
        f = math.ceil(w / size)
        nw, nh = w // f, h // f
        out = [0.0] * (nw * nh * 4)
        for y in range(nh):
            for x in range(nw):
                s = ((y * f) * w + x * f) * 4
                d = (y * nw + x) * 4
                out[d:d + 4] = px[s:s + 4]
        path = os.path.join(_TMP, "ui_small.jpg")
        _save_pixels(out, nw, nh, path)
        w, h = nw, nh
    b64, mime, _ = _encode(path)
    return {"text": f"ui {w}x{h} file:{path}", "image": b64, "mime": mime, "path": path}
