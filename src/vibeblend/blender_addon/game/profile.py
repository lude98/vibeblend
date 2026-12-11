"""Target profile: explicit asset config > file profile (scene property) > defaults.

Camera, platform and importance tables live here and nowhere else (spec 12, 25). The camera gives the projected
pixels per metre in the design case; importance scales the texel target; the platform caps resolution and sets the
silhouette error and triangle recommendation (recommendations, never locks)."""
import difflib
import json
import math

import bpy

PROP = "vb_game_profile"
DEFAULTS = {
    "engine": "unreal", "platform": "pc_high", "camera": "first_person", "importance": "standard",
    "nanite": False, "workflow": "midpoly", "texel": "auto", "res": "auto", "margin_px": None, "merge": "all",
    "kind": "prop",
}
KINDS = ("prop", "jointed")  # jointed: rigid parts on bones, one skeletal mesh (SK_<Asset>)
EXPORT_ONLY = ("nanite",)  # read by export and engine_verify only: earlier steps do not hash them


def key_config(cfg):
    """The config as the steps before export hash it: without step_params, export-only keys at their default (so
    toggling Nanite re-runs the export, not unwrap; configs without them keep the keys they always had), without
    lightmap (the merge step's own key: it hashes it in its params) and compress (export's own key). kind='prop' is
    left out too: static props keep the key they always had."""
    return {k: (DEFAULTS[k] if k in EXPORT_ONLY else v) for k, v in cfg.items()
            if k not in ("step_params", "lightmap", "compress") and not (k == "kind" and v == "prop")}

# perspective: px/m = image_px / (2 * distance_m * tan(fov_v / 2)); ortho: px/m = image_px / view_height_m
CAMERAS = {
    "first_person": {"type": "persp", "image_px": 1080, "fov_v_deg": 58.7, "distance_m": 0.938},  # 1024 px/m
    "third_person": {"type": "persp", "image_px": 1080, "fov_v_deg": 50.0, "distance_m": 2.26},   # 512 px/m
    "topdown": {"type": "persp", "image_px": 1080, "fov_v_deg": 45.0, "distance_m": 6.0},         # 217 px/m
    "ortho_2_5d": {"type": "ortho", "image_px": 1080, "view_height_m": 6.0},                      # 180 px/m
}
CAMERA_KEYS = ("image_px", "distance_m", "fov_v_deg", "view_height_m")
IMPORTANCE = {"hero": 2.0, "standard": 1.0, "background": 0.5}
PLATFORMS = {
    "pc_high": {"max_res": 4096, "sil_px": 0.5, "tris": {"hero": 60000, "standard": 20000, "background": 4000}},
    "console": {"max_res": 4096, "sil_px": 0.5, "tris": {"hero": 40000, "standard": 12000, "background": 3000}},
    "mobile": {"max_res": 2048, "sil_px": 1.0, "tris": {"hero": 8000, "standard": 3000, "background": 800}},
}


def file_profile(scene=None):
    sc = scene or bpy.context.scene
    try:
        return json.loads(sc.get(PROP) or "{}")
    except ValueError:
        return {}


def set_file_profile(scene=None, **kw):
    sc = scene or bpy.context.scene
    d = file_profile(sc)
    d.update(kw)
    sc[PROP] = json.dumps(d, sort_keys=True)
    return d


def resolve(explicit, scene=None):
    d = dict(DEFAULTS)
    d.update(file_profile(scene))
    d.update(explicit or {})
    return d


def margin_px(value, res):
    """UV island margin in pixels matched to the mip levels: explicit value, else max(res) / 128 (16 px at 2048,
    4 px at 512, 32 px at 4096), at least 2."""
    if value:
        return int(value)
    r = max(res) if isinstance(res, (list, tuple)) else int(res)
    return max(2, r // 128)


# --- camera, platform, budgets ---------------------------------------------------------------------------------
def _from_camera_object(name, scene):
    o = bpy.data.objects.get(name)
    if o is None or o.type != "CAMERA":
        raise ValueError(f"camera_object {name!r} not found")
    r = (scene or bpy.context.scene).render
    px_x = r.resolution_x * r.resolution_percentage / 100.0
    px_y = r.resolution_y * r.resolution_percentage / 100.0
    cam = o.data
    fit = cam.sensor_fit
    vertical = fit == "VERTICAL" or (fit == "AUTO" and px_y > px_x)
    aspect = px_y / px_x if px_x else 1.0
    if cam.type == "ORTHO":
        h = cam.ortho_scale if vertical else cam.ortho_scale * aspect
        return {"type": "ortho", "image_px": px_y, "view_height_m": h}
    fov = cam.angle if vertical else 2.0 * math.atan(math.tan(cam.angle / 2.0) * aspect)
    return {"type": "persp", "image_px": px_y, "fov_v_deg": math.degrees(fov)}


def camera(cfg, scene=None):
    """Design-case camera: preset (or dict) + camera_object + explicit keys (image_px, distance_m, fov_v_deg,
    view_height_m), later ones winning."""
    name = cfg.get("camera", "first_person")
    if isinstance(name, dict):
        cam = dict(name)
    elif name in CAMERAS:
        cam = dict(CAMERAS[name])
    else:
        raise ValueError(f"unknown camera {name!r}")
    if cfg.get("camera_object"):
        cam.update(_from_camera_object(cfg["camera_object"], scene))
    for k in CAMERA_KEYS:
        if cfg.get(k) is not None:
            cam[k] = cfg[k]
    return cam


def _positive(cam, key):
    try:
        v = float(cam.get(key))
    except (TypeError, ValueError):
        v = 0.0
    if not v > 0:
        raise ValueError(f"{key} must be > 0")
    return v


def px_per_m(cam):
    """Projected pixels per metre of the design case (spec 12)."""
    if cam.get("type") == "ortho":
        return _positive(cam, "image_px") / _positive(cam, "view_height_m")
    fov = _positive(cam, "fov_v_deg")
    if fov >= 180:
        raise ValueError("fov_v_deg must be < 180")
    return _positive(cam, "image_px") / (2.0 * _positive(cam, "distance_m") * math.tan(math.radians(fov) / 2.0))


def platform(cfg):
    p = cfg.get("platform", "pc_high")
    if isinstance(p, dict):
        d = dict(PLATFORMS["pc_high"])
        d.update(p)
        return d
    if p not in PLATFORMS:
        raise ValueError(f"unknown platform {p!r}")
    return PLATFORMS[p]


def importance(cfg):
    i = cfg.get("importance", "standard")
    if i not in IMPORTANCE:
        raise ValueError(f"unknown importance {i!r}")
    return IMPORTANCE[i]


def texel_target(cfg, scene=None):
    """Target texel density in px/m: an explicit number wins, else camera px/m x importance factor."""
    t = cfg.get("texel", "auto")
    if t not in (None, "auto"):
        return float(t)
    return px_per_m(camera(cfg, scene)) * importance(cfg)


def silhouette_px(cfg):
    return float(platform(cfg)["sil_px"])


def segments_for(radius_m, angle_rad, cfg, scene=None):
    """Segments for a rounding of radius_m over angle_rad so the polygon's sagitta stays below the platform's
    silhouette error at the design distance: n = ceil(angle / (2 acos(1 - e / r))), e = sil_px / px_per_m."""
    e = silhouette_px(cfg) / px_per_m(camera(cfg, scene))
    if radius_m <= 0:
        return 1
    half = math.acos(max(-1.0, 1.0 - e / radius_m))
    n = math.ceil(angle_rad / (2.0 * half) - 1e-9)
    return min(max(n, 1), 12)


def tri_budget(cfg):
    if cfg.get("tris_budget"):
        return int(cfg["tris_budget"])
    return int(platform(cfg)["tris"][cfg.get("importance", "standard")])


def max_res(cfg):
    return int(platform(cfg)["max_res"])


def res_candidates(cfg):
    """Power-of-two texture sizes (square or 2:1, wide) from 256 up to the platform maximum, smallest first."""
    mx = max_res(cfg)
    cands = []
    s = 256
    while s <= mx:
        cands.append((s, s))
        if 2 * s <= mx:
            cands.append((2 * s, s))
        s *= 2
    return sorted(cands, key=lambda wh: (wh[0] * wh[1], wh[0] - wh[1]))


def auto_res(area_m2, density, cfg, efficiency=0.6):
    """Smallest power-of-two texture (square or 2:1) holding area_m2 at density px/m with the given packing
    efficiency -> (w, h, capped). capped=True: the platform maximum is too small for the target."""
    need = area_m2 * density * density / efficiency
    mx = max_res(cfg)
    for w, h in res_candidates(cfg):
        if w * h >= need:
            return w, h, False
    return mx, mx, True


def validate(cfg, scene=None):
    """Problems of a resolved profile as short texts (unknown names with suggestions, non-positive camera values)."""
    from .asset import MERGE_MODES, _suggest
    errs = []
    for key, pool in (("camera", CAMERAS), ("platform", PLATFORMS), ("importance", IMPORTANCE),
                      ("merge", MERGE_MODES)):
        v = cfg.get(key)
        if isinstance(v, str) and v not in pool:
            errs.append(f"unknown {key} {v!r}{_suggest(v, list(pool))}")
    k = cfg.get("kind")
    if isinstance(k, str) and k not in KINDS:
        near = difflib.get_close_matches(k, KINDS, n=1, cutoff=0.5)
        errs.append(f"unknown kind {k!r}" + (f" (did you mean {near[0]!r})" if near else f" (one of {', '.join(KINDS)})"))
    elif k is not None and not isinstance(k, str):
        errs.append(f"kind must be one of {', '.join(KINDS)}, not {k!r}")
    m = cfg.get("merge")
    if m is not None and not isinstance(m, (str, dict)):
        errs.append(f"merge must be one of {', '.join(MERGE_MODES)} or {{mesh: [parts]}}, not {m!r}")
    if not errs:
        try:
            px_per_m(camera(cfg, scene))
        except ValueError as e:
            errs.append(str(e))
    return errs
