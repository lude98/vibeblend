"""Provenance stamps on outputs, who-changed tracking (AI code vs. human) and ownership of VibeBlend modifiers.

Changes made while the executor runs AI code count as 'ai'; any other depsgraph change counts as 'human'; changes of
unknown origin (other session, before loading) count as 'human' too, so they stay protected."""
import json
import math

import bpy

from . import facets, ids

PROV = "vb_prov"
MODS = "vb_mods"


class _Runtime:
    def __init__(self):
        self.in_call = False  # executor is running AI code
        self.in_step = False  # the step runner is writing outputs
        self.edits = {}       # session_uid -> 'ai' | 'human'


runtime = _Runtime()

FACETS = {
    "geometry": lambda o: facets.geometry(o.data),
    "uv": lambda o: facets.uv_layout(o.data),
    "arrangement": lambda o: facets.arrangement([o]),
    "armature": lambda o: facets.armature(o.data),
    "weights": lambda o: facets.weights(o),
    "materials": lambda o: facets.combine(*(facets.material(s.material) if s.material else "-" for s in o.material_slots)),
}


def fingerprint(obj, which):
    return {f: FACETS[f](obj) for f in which}


def _load(idb, prop):
    try:
        return json.loads(idb.get(prop) or "{}")
    except ValueError:
        return {}


def stamp(idb, step_key, run_id, fps):
    """Record that step_key (run run_id) produced idb with these facet fingerprints."""
    d = _load(idb, PROV)
    d[step_key] = {"run": run_id, "fp": fps}
    idb[PROV] = json.dumps(d, sort_keys=True)
    forget(idb)


def provenance(idb):
    return _load(idb, PROV)


def forget(idb):
    runtime.edits.pop(idb.session_uid, None)
    data = getattr(idb, "data", None)
    if data is not None:
        runtime.edits.pop(data.session_uid, None)


def who(idb):
    """Who edited idb: the object, its data, its materials and their images count."""
    kinds = _kinds(idb)
    return "ai" if "ai" in kinds and "human" not in kinds else "human"


def origin_unknown(idb):
    """No change to idb was seen in this session (made before loading or in another Blender): counts as human.
    Unsaved pixels in one of its images were painted in this session (Texture Paint updates no depsgraph): known."""
    return idb is not None and not (_kinds(idb) - {None}) and not any(i.is_dirty for i in _images(idb))


def _images(idb):
    for s in getattr(idb, "material_slots", ()):
        m = s.material
        for n in (m.node_tree.nodes if m is not None and m.use_nodes and m.node_tree else ()):
            img = getattr(n, "image", None)
            if img is not None:
                yield img


def _kinds(idb):
    kinds = {runtime.edits.get(idb.session_uid)}
    data = getattr(idb, "data", None)
    if data is not None:
        kinds.add(runtime.edits.get(data.session_uid))
    for s in getattr(idb, "material_slots", ()):
        if s.material is not None:
            kinds.add(runtime.edits.get(s.material.session_uid))
    kinds |= {runtime.edits.get(img.session_uid) for img in _images(idb)}
    return kinds


def state(idb, step_key=None):
    """'ok' | 'edited_ai' | 'edited_human' | 'missing' for the facets step_key (or any step) stamped on idb."""
    if idb is None:
        return "missing"
    prov = _load(idb, PROV)
    entries = [prov[step_key]] if step_key in prov else ([] if step_key else list(prov.values()))
    for e in entries:
        if fingerprint(idb, e["fp"].keys()) != e["fp"]:
            return "edited_" + who(idb)
    return "ok"


def on_depsgraph(scene, depsgraph):
    for u in depsgraph.updates:  # also inside steps: cached digests of dense meshes must follow every change
        idb = getattr(u.id, "original", u.id)
        if isinstance(idb, (bpy.types.Mesh, bpy.types.Armature)):
            facets.bump(idb.session_uid)
        elif isinstance(idb, bpy.types.Object) and u.is_updated_geometry and isinstance(idb.data, bpy.types.Mesh):
            facets.bump(idb.data.session_uid)
    if runtime.in_step:
        return
    kind = "ai" if runtime.in_call else "human"
    for u in depsgraph.updates:
        idb = getattr(u.id, "original", u.id)
        if isinstance(idb, bpy.types.Object):
            if not (u.is_updated_geometry or u.is_updated_transform):
                continue
        elif not isinstance(idb, (bpy.types.Mesh, bpy.types.Armature, bpy.types.Material, bpy.types.Image)):
            continue
        k = idb.session_uid
        if runtime.edits.get(k) != "human":
            runtime.edits[k] = kind


# --- modifiers owned by steps (stored on the object: modifiers cannot hold custom properties) ---------------------
def jsonable(v):
    if isinstance(v, bpy.types.ID):
        return {"__id__": [type(v).__name__, v.name]}
    if hasattr(v, "__len__") and not isinstance(v, str):
        return [jsonable(x) for x in v]
    return v


def same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        try:
            return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-7)
        except (TypeError, ValueError):
            return False
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def modifier_marks(obj):
    return _load(obj, MODS)


def mark_modifier(obj, mod, step_key, params):
    d = _load(obj, MODS)
    d[facets.mod_key(mod)] = {"step": step_key, "params": params}
    obj[MODS] = json.dumps(d, sort_keys=True)


def drop_marks(obj, step_key):
    """Forget step_key's modifier marks on obj (the step marks the modifiers it keeps again right after)."""
    d = {k: e for k, e in _load(obj, MODS).items() if e.get("step") != step_key}
    obj[MODS] = json.dumps(d, sort_keys=True)


def own_modifiers(obj, step_key):
    return {k: e for k, e in _load(obj, MODS).items() if e.get("step") == step_key}


def find_modifier(obj, key):
    return next((m for m in obj.modifiers if facets.mod_key(m) == key), None)


def modifier_params_changed(obj, mod):
    e = _load(obj, MODS).get(facets.mod_key(mod))
    if not e:
        return {}
    out = {}
    for k, v in e["params"].items():
        cur = jsonable(getattr(mod, k, None))
        if not same(cur, v):
            out[k] = cur
    return out
