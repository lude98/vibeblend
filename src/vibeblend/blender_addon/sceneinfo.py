"""Compact scene summaries, object details, RNA non-default dumps and scene diffs.

Everything here is designed to minimise tokens: defaults are omitted, floats are
rounded, related facts are packed into one line.
"""
import fnmatch
import math

import bpy

from . import compat
from .fmt import deg, is_one, is_zero, num, vec

# ---------------------------------------------------------------- one-liners


def _light_desc(lt):
    s = f"{lt.type} {num(lt.energy, 1)}W"
    if tuple(round(c, 3) for c in lt.color) != (1.0, 1.0, 1.0):
        s += f" col{vec(lt.color, 2)}"
    if lt.type == "SPOT":
        s += f" cone{num(math.degrees(lt.spot_size), 0)}"
    if lt.type == "AREA":
        s += f" size{num(lt.size, 2)}"
    return s


def obj_line(ob, scene=None, detail=1):
    """One compact line describing an object."""
    p = [ob.name, ob.type]
    if detail <= 0:
        return " ".join(p)
    d = ob.data
    if ob.type == "LIGHT" and d:
        p[-1] = "LIGHT:" + _light_desc(d)
    elif ob.type == "CAMERA" and d:
        s = f"lens{num(d.lens, 1)}" if d.type == "PERSP" else d.type
        if scene and scene.camera == ob:
            s += "*"
        p.append(s)
    elif ob.type == "EMPTY":
        p[-1] = "EMPTY:" + ob.empty_display_type
    if ob.parent:
        p.append(f"^{ob.parent.name}")
    p.append("@" + vec(ob.location, 3))
    if ob.rotation_mode == "QUATERNION":
        if not (abs(ob.rotation_quaternion[0] - 1) < 1e-6 and is_zero(ob.rotation_quaternion[1:])):
            p.append("q" + vec(ob.rotation_quaternion, 3))
    elif ob.rotation_mode == "AXIS_ANGLE":
        p.append("aa" + vec(ob.rotation_axis_angle, 3))
    elif not is_zero(ob.rotation_euler):
        p.append("r" + deg(ob.rotation_euler))
    if not is_one(ob.scale):
        sc = ob.scale
        p.append("s" + (num(sc[0]) if abs(sc[0] - sc[1]) < 1e-6 and abs(sc[0] - sc[2]) < 1e-6 else vec(sc)))
    if ob.type in {"MESH", "CURVE", "FONT", "SURFACE", "META", "CURVES", "POINTCLOUD", "VOLUME", "GREASEPENCIL"}:
        if not is_zero(ob.dimensions):
            p.append("d" + vec(ob.dimensions, 2))
    if ob.type == "MESH" and d:
        p.append(f"v{len(d.vertices)} f{len(d.polygons)}")
    if detail >= 1:
        mats = [s.material.name if s.material else "-" for s in ob.material_slots]
        if mats:
            p.append("m[" + ",".join(mats) + "]")
        if ob.modifiers:
            p.append("mods[" + ",".join(_mod_short(m) for m in ob.modifiers) + "]")
        if ob.constraints:
            p.append("con[" + ",".join(c.type for c in ob.constraints) + "]")
        if ob.animation_data and ob.animation_data.action:
            p.append("anim")
    flags = []
    if ob.hide_viewport or (scene and not _visible(ob)):
        flags.append("hidden")
    if ob.hide_render:
        flags.append("norender")
    if flags:
        p.append("!" + ",".join(flags))
    return " ".join(p)


def _visible(ob):
    try:
        return ob.visible_get()
    except Exception:
        return True


def _mod_short(m):
    t = m.type
    try:
        if t == "SUBSURF":
            return f"SUBSURF{m.levels}/{m.render_levels}"
        if t == "BEVEL":
            return f"BEVEL{num(m.width, 3)}x{m.segments}"
        if t == "ARRAY":
            return f"ARRAYx{m.count}"
        if t == "SOLIDIFY":
            return f"SOLIDIFY{num(m.thickness, 3)}"
        if t == "NODES":
            return f"GN:{m.node_group.name if m.node_group else '-'}"
        if t == "BOOLEAN":
            tgt = m.object.name if m.operand_type == "OBJECT" and m.object else (m.collection.name if m.collection else "-")
            return f"BOOL:{m.operation[:3]}:{tgt}"
        if t == "MIRROR":
            ax = "".join(a for a, u in zip("XYZ", m.use_axis) if u)
            return f"MIRROR{ax}"
    except Exception:
        pass
    if not m.show_viewport:
        t += "(off)"
    return t


def scene_header(scene=None):
    sc = scene or bpy.context.scene
    r = sc.render
    eng = r.engine.replace("BLENDER_", "")
    parts = [f"scene '{sc.name}'", f"f{sc.frame_current}[{sc.frame_start}-{sc.frame_end}]@{num(r.fps / r.fps_base, 2)}fps",
             eng, f"{r.resolution_x}x{r.resolution_y}" + (f"@{r.resolution_percentage}%" if r.resolution_percentage != 100 else "")]
    if sc.camera:
        parts.append(f"cam:{sc.camera.name}")
    if sc.world:
        parts.append(f"world:{sc.world.name}")
    us = sc.unit_settings
    if us.system != "METRIC" or abs(us.scale_length - 1) > 1e-6:
        parts.append(f"units:{us.system}x{num(us.scale_length)}")
    try:
        mode = bpy.context.mode
        if mode != "OBJECT":
            parts.append(f"mode:{mode}")
    except Exception:
        pass
    ao = bpy.context.view_layer.objects.active if bpy.context.view_layer else None
    if ao:
        parts.append(f"active:{ao.name}")
    sel = [o.name for o in sc.objects if o.select_get()] if len(sc.objects) < 5000 else []
    if sel and not (len(sel) == 1 and ao and sel[0] == ao.name):
        parts.append("sel:" + ",".join(sel[:10]) + (f"+{len(sel) - 10}" if len(sel) > 10 else ""))
    return " ".join(parts)


def _match(ob, flt, cache=None):
    if not flt:
        return True
    for f in flt.split(","):
        f = f.strip()
        if not f:
            continue
        if f.isupper() and ob.type == f:
            return True
        if fnmatch.fnmatchcase(ob.name, f) or fnmatch.fnmatch(ob.name.lower(), f.lower()):
            return True
        if f.startswith("#"):  # direct member of that collection (name set built once per listing)
            names = cache.get(f) if cache is not None else None
            if names is None:
                sc = bpy.context.scene
                c = bpy.data.collections.get(f[1:]) or (sc.collection if f[1:] == sc.collection.name else None)
                if cache is None:  # single lookup
                    if c is not None and c.objects.get(ob.name) is not None:
                        return True
                    continue
                names = cache[f] = set(c.objects.keys()) if c is not None else set()
            if ob.name in names:
                return True
    return False


def scene_summary(flt="", detail=1, limit=150):
    """Objects grouped by collection.  flt: comma list of globs / TYPES / #Collection."""
    sc = bpy.context.scene
    lines = [scene_header(sc)]
    data_counts = []
    for attr in ("meshes", "materials", "node_groups", "images", "actions", "cameras", "lights", "collections", "worlds", "texts"):
        n = len(getattr(bpy.data, attr))
        if n:
            data_counts.append(f"{attr}:{n}")
    lines.append("data " + " ".join(data_counts))
    shown = 0
    total = 0
    seen = set()
    mcache = {}

    def walk(coll, depth):
        nonlocal shown, total
        objs = [o for o in coll.objects if o.name not in seen and _match(o, flt, mcache)]
        children = list(coll.children)
        if coll != sc.collection:
            flags = ""
            lc = _layer_coll(coll)
            if lc is not None and (lc.exclude or lc.hide_viewport):
                flags = " !excluded" if lc.exclude else " !hidden"
            if objs or children:
                lines.append(" " * (depth - 1) + f"[{coll.name}]{flags}")
        for o in sorted(objs, key=lambda o: o.name):
            seen.add(o.name)
            total += 1
            if shown < limit:
                lines.append(" " * depth + obj_line(o, sc, detail))
                shown += 1
        for c in children:
            walk(c, depth + 1)

    walk(sc.collection, 0)
    if total > shown:
        lines.append(f"... +{total - shown} more objects (use filter / limit)")
    if total == 0:
        lines.append("(no objects" + (f" matching '{flt}')" if flt else ")"))
    return "\n".join(lines)


def _layer_coll(coll):
    def rec(lc):
        if lc.collection == coll:
            return lc
        for c in lc.children:
            r = rec(c)
            if r:
                return r
        return None
    try:
        return rec(bpy.context.view_layer.layer_collection)
    except Exception:
        return None


# ---------------------------------------------------------------- RNA dump

_SKIP_PROPS = {"rna_type", "name_full", "original", "users", "session_uid", "is_evaluated", "tag", "is_runtime_data",
               "use_fake_user", "use_extra_user", "is_embedded_data", "is_missing", "is_library_indirect", "library",
               "library_weak_reference", "asset_data", "override_library", "preview", "bl_rna", "id_type",
               "is_editmode", "is_linked_packed", "deep_hash", "id_properties_ensure", "is_editable"}


def _val(v):
    if isinstance(v, float):
        return num(v)
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, bpy.types.ID):
        return f"'{v.name}'"
    if isinstance(v, str):
        return repr(v) if (" " in v or not v) else v
    if hasattr(v, "__len__") and not isinstance(v, bpy.types.bpy_struct):
        try:
            return vec(v)
        except Exception:
            pass
    if isinstance(v, set):
        return "{" + ",".join(sorted(v)) + "}"
    return str(v)


def rna_nondefault(struct, include_all=False, maxn=80, prefix=""):
    """'prop=value' for every property that differs from its RNA default."""
    out = []
    for p in struct.bl_rna.properties:
        pid = p.identifier
        if pid in _SKIP_PROPS:
            continue
        try:
            v = getattr(struct, pid)
        except Exception:
            continue
        if p.type == "COLLECTION":
            try:
                n = len(v)
            except Exception:
                continue
            if n:
                out.append(f"{prefix}{pid}[{n}]")
            continue
        if p.type == "POINTER":
            if v is None:
                continue
            if isinstance(v, bpy.types.ID):
                out.append(f"{prefix}{pid}='{v.name}'")
            elif include_all:
                out.append(f"{prefix}{pid}:{type(v).__name__}")
            continue
        try:
            if p.type in ("FLOAT", "INT", "BOOLEAN") and getattr(p, "array_length", 0):
                dv = tuple(p.default_array)
                cur = tuple(v)
                if len(dv) == len(cur) and all(abs(float(a) - float(b)) < 1e-6 for a, b in zip(dv, cur)) and not include_all:
                    continue
                if p.type == "FLOAT" and p.subtype in ("EULER", "ANGLE"):
                    out.append(f"{prefix}{pid}=" + deg(cur) + "deg")
                else:
                    out.append(f"{prefix}{pid}=" + vec(cur))
                continue
            if p.type == "ENUM":
                dv = p.default_flag if p.is_enum_flag else p.default
            else:
                dv = p.default
            if not include_all:
                if p.type == "FLOAT":
                    if abs(float(v) - float(dv)) < 1e-6:
                        continue
                elif v == dv:
                    continue
                elif p.type == "STRING" and not v:
                    continue
            if p.type == "FLOAT" and p.subtype == "ANGLE":
                out.append(f"{prefix}{pid}={num(math.degrees(v), 2)}deg")
            else:
                out.append(f"{prefix}{pid}={_val(v)}")
        except Exception:
            continue
        if len(out) >= maxn:
            out.append("...")
            break
    return out


# ---------------------------------------------------------------- object detail


def object_detail(ob):
    sc = bpy.context.scene
    L = [obj_line(ob, sc, 1)]
    mw = ob.matrix_world
    if ob.parent or ob.constraints:
        L.append(f"world@{vec(mw.translation)}")
    try:
        bb = [mw @ __import__('mathutils').Vector(c) for c in ob.bound_box]
        mn = [min(c[i] for c in bb) for i in range(3)]
        mx = [max(c[i] for c in bb) for i in range(3)]
        if ob.type not in {"EMPTY", "LIGHT", "CAMERA"}:
            L.append(f"bbox_world min{vec(mn)} max{vec(mx)}")
    except Exception:
        pass
    if ob.data is not None:
        L.append(f"data {type(ob.data).__name__}'{ob.data.name}' users{ob.data.users}")
    d = ob.data
    if ob.type == "MESH" and d:
        tri = sum(len(p.vertices) - 2 for p in d.polygons) if len(d.polygons) < 200000 else "?"
        s = f"mesh v{len(d.vertices)} e{len(d.edges)} f{len(d.polygons)} tris{tri}"
        if d.uv_layers:
            s += " uv[" + ",".join(u.name for u in d.uv_layers) + "]"
        attrs = [a.name for a in d.attributes if not a.name.startswith(".") and a.name not in
                 ("position", "sharp_face", "sharp_edge", "material_index", "UVMap", ".edge_verts", ".corner_vert", ".corner_edge")
                 and a.name not in {u.name for u in d.uv_layers}]
        if attrs:
            s += " attr[" + ",".join(attrs[:12]) + "]"
        if d.shape_keys:
            s += " shapekeys[" + ",".join(k.name for k in d.shape_keys.key_blocks) + "]"
        smooth = sum(1 for p in d.polygons if p.use_smooth) if len(d.polygons) < 200000 else -1
        if smooth >= 0 and len(d.polygons):
            s += " smooth" if smooth == len(d.polygons) else (" flat" if smooth == 0 else f" smooth{smooth}/{len(d.polygons)}")
        L.append(s)
        try:
            dg = bpy.context.evaluated_depsgraph_get()
            ev = ob.evaluated_get(dg)
            me = ev.data
            if ob.modifiers and me:
                n = 0
                if any(m.type == "NODES" for m in ob.modifiers):
                    for i, inst in enumerate(dg.object_instances):
                        if i > 200000:
                            break
                        if inst.is_instance and inst.parent and inst.parent.original == ob:
                            n += 1
                if n or len(me.vertices) != len(d.vertices):
                    L.append(f"evaluated v{len(me.vertices)} f{len(me.polygons)}" + (f" instances{n}" if n else ""))
        except Exception:
            pass
    elif ob.type == "LIGHT" and d:
        L.append("light " + " ".join(rna_nondefault(d, maxn=25)))
    elif ob.type == "CAMERA" and d:
        L.append("camera " + " ".join(rna_nondefault(d, maxn=25)))
    elif ob.type in ("CURVE", "FONT") and d:
        L.append("curve " + " ".join(rna_nondefault(d, maxn=25)))
    for m in ob.modifiers:
        flags = "" if m.show_viewport else " (viewport off)"
        flags += "" if m.show_render else " (render off)"
        skip = ("name=", "type=", "show_", "open_", "is_override", "persistent_uid", "is_active", "use_pin_to_last", "execution_time")
        if m.type == "BEVEL":  # width / width_pct share one DNA field
            skip += ("width=",) if m.offset_type == "PERCENT" else ("width_pct=",)
        L.append(f"mod '{m.name}' {m.type}{flags}: " + " ".join(x for x in rna_nondefault(m, maxn=30) if not x.startswith(skip)))
        if m.type == "NODES" and m.node_group:
            ins = []
            for item, v in compat.gn_inputs(m):
                ins.append(f"{item.name}[{item.identifier}]={_val(v) if not hasattr(v, 'to_list') else vec(v.to_list())}")
            if ins:
                L.append("  inputs " + " ".join(ins))
    for c in ob.constraints:
        L.append(f"con '{c.name}' {c.type}: " + " ".join(x for x in rna_nondefault(c, maxn=20) if not x.startswith(("name=", "type=", "show_expanded"))))
    for i, slot in enumerate(ob.material_slots):
        if slot.material:
            L.append(f"mat[{i}] '{slot.material.name}' link={slot.link}" + (f" {material_brief(slot.material)}" if slot.material else ""))
    fcs = compat.id_fcurves(ob)
    if fcs:
        ad = ob.animation_data
        keys = []
        for fc in fcs[:20]:
            kp = fc.keyframe_points
            if len(kp):
                keys.append(f"{fc.data_path}[{fc.array_index}]:{len(kp)}k f{num(kp[0].co.x, 1)}-{num(kp[-1].co.x, 1)}")
        L.append(f"anim action'{ad.action.name}' " + " ".join(keys) + (f" +{len(fcs) - 20}" if len(fcs) > 20 else ""))
    if ob.children:
        L.append("children " + ",".join(c.name for c in ob.children[:30]))
    L.append("colls " + ",".join(c.name for c in ob.users_collection))
    props = [k for k in ob.keys() if not k.startswith("_")]
    if props:
        L.append("props " + " ".join(f"{k}={_val(ob[k]) if not hasattr(ob[k], 'to_dict') else '{..}'}" for k in props[:20]))
    return "\n".join(L)


def _gn_inputs(tree):
    out = []
    try:
        for item in tree.interface.items_tree:
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and item.socket_type != "NodeSocketGeometry":
                out.append(item)
    except Exception:
        pass
    return out


def material_brief(mat):
    """Short material description: key Principled values or node count."""
    nt = getattr(mat, "node_tree", None)
    if not nt:
        return f"col{vec(mat.diffuse_color, 2)}"
    bsdf = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    s = f"nodes{len(nt.nodes)}"
    if bsdf:
        parts = []
        for key, short in (("Base Color", "col"), ("Metallic", "met"), ("Roughness", "rough"), ("Emission Strength", "emit"), ("Transmission Weight", "trans"), ("Alpha", "alpha")):
            sock = bsdf.inputs.get(key)
            if sock is None:
                continue
            if sock.is_linked:
                parts.append(f"{short}=<linked>")
                continue
            v = sock.default_value
            if key == "Base Color":
                parts.append(f"{short}{vec(v[:3], 2)}")
            elif key == "Emission Strength":
                if v > 0:
                    parts.append(f"{short}{num(v, 2)}")
            elif key == "Transmission Weight" and v == 0:
                continue
            elif key == "Alpha" and v == 1:
                continue
            else:
                parts.append(f"{short}{num(v, 2)}")
        s += " " + " ".join(parts)
    return s


# ---------------------------------------------------------------- snapshot / diff

def _r(v, p=4):
    return tuple(round(c, p) for c in v)


def snapshot():
    """Cheap fingerprint of the scene used to report what an exec changed."""
    sc = bpy.context.scene
    objs = {}
    in_scene = set(sc.objects.keys())  # `name in sc.objects` is a linear scan -> O(n^2) on big scenes
    for ob in bpy.data.objects:
        d = ob.data
        insc = ob.name in in_scene
        st = {
            "t": ob.type,
            "loc": _r(ob.location), "rot": _r(ob.rotation_euler if ob.rotation_mode not in ("QUATERNION", "AXIS_ANGLE") else ob.rotation_quaternion),
            "scl": _r(ob.scale),
            "par": ob.parent.name if ob.parent else None,
            "data": d.name if d else None,
            "mats": tuple(s.material.name if s.material else "" for s in ob.material_slots),
            "mods": tuple(m.name for m in ob.modifiers),
            "hide": (ob.hide_viewport, ob.hide_render, ob.hide_get() if insc else None),
            "insc": insc,
        }
        if ob.get("vb_gen"):  # generated game data: summarised per asset in diff()
            st["gen"] = ob.get("vb_gen_of") or "VB_Generated"
        if ob.type == "MESH" and d:
            st["geo"] = (len(d.vertices), len(d.edges), len(d.polygons))
        if ob.type == "LIGHT" and d:
            st["light"] = (d.type, round(d.energy, 3), _r(d.color, 3))
        if ob.modifiers:
            st["modsig"] = tuple(_mod_short(m) for m in ob.modifiers)
        ad = ob.animation_data
        st["anim"] = (ad.action.name if ad and ad.action else None, sum(len(fc.keyframe_points) for fc in compat.id_fcurves(ob)) if ad and ad.action else 0)
        objs[ob.name] = st
    data = {}
    gen_data = {ob.data.name for ob in bpy.data.objects if ob.data is not None and ob.get("vb_gen")}
    for attr in ("materials", "meshes", "node_groups", "images", "collections", "worlds", "actions", "cameras", "lights", "texts", "curves", "scenes"):
        coll = getattr(bpy.data, attr, None)
        if coll is not None:
            if attr in ("meshes", "images", "collections"):
                data[attr] = {k for k, v in coll.items() if not v.get("vb_gen") and k not in gen_data}
            else:
                data[attr] = set(coll.keys())
    trees = {}
    for m in bpy.data.materials:
        if m.node_tree:
            trees["mat:" + m.name] = (len(m.node_tree.nodes), len(m.node_tree.links), _tree_sig(m.node_tree))
    for g in bpy.data.node_groups:
        trees["ng:" + g.name] = (len(g.nodes), len(g.links), _tree_sig(g))
    for w in bpy.data.worlds:
        if w.node_tree:
            trees["world:" + w.name] = (len(w.node_tree.nodes), len(w.node_tree.links), _tree_sig(w.node_tree))
    r = sc.render
    settings = {
        "engine": r.engine, "res": (r.resolution_x, r.resolution_y, r.resolution_percentage),
        "frames": (sc.frame_start, sc.frame_end, sc.frame_current), "camera": sc.camera.name if sc.camera else None,
        "world": sc.world.name if sc.world else None, "fps": r.fps,
    }
    try:
        settings["mode"] = bpy.context.mode
    except Exception:
        pass
    colls = {c.name: tuple(sorted(o.name for o in c.objects)) for c in bpy.data.collections if not c.get("vb_gen")}
    return {"objs": objs, "data": data, "trees": trees, "settings": settings, "colls": colls, "scene": sc.name}


def _tree_sig(nt):
    """Cheap signature of unlinked input values so edits to node values are detected."""
    h = 0
    try:
        for n in nt.nodes:
            for s in n.inputs:
                if s.is_linked or not hasattr(s, "default_value"):
                    continue
                v = s.default_value
                try:
                    h = hash((h, tuple(round(x, 4) for x in v)))
                except TypeError:
                    h = hash((h, round(v, 4) if isinstance(v, float) else str(v)))
    except Exception:
        pass
    return h


_LABEL = {"loc": "loc", "rot": "rot", "scl": "scale", "par": "parent", "data": "data", "mats": "mats",
          "mods": "mods", "hide": "vis", "geo": "geo", "light": "light", "anim": "anim", "modsig": "mods", "insc": "in_scene"}


def _fmt_change(k, a, b):
    if k == "rot" and len(b) == 3:
        return f"rot{deg(a)}->{deg(b)}"
    if k in ("loc", "scl"):
        return f"{_LABEL[k]}{vec(a)}->{vec(b)}"
    if k == "geo":
        return f"v{a[0]}->{b[0]} f{a[2]}->{b[2]}"
    if k == "mods":
        return None  # reported via modsig
    if k == "modsig":
        return "mods[" + ",".join(b) + "]"
    if k == "mats":
        return "m[" + ",".join(b) + "]"
    if k == "hide":
        return f"hide(vp,rnd,view)={tuple(int(bool(x)) for x in b)}"
    if k == "anim":
        return f"anim {b[0]}:{b[1]}keys"
    if k == "light":
        return f"light {b[0]} {num(b[1])}W col{vec(b[2], 2)}"
    return f"{_LABEL.get(k, k)}:{a}->{b}"


def _dup_note(n, bo, ao):
    """Flag a new object that exactly overlaps an existing one (typical after re-running a script)."""
    st = bo[n]
    if not st.get("insc") or st["t"] != "MESH":  # curves/text carry no geometry signature here
        return ""
    key = ("t", "loc", "rot", "scl", "geo")
    for m, other in bo.items():  # pre-existing objects, or Name vs Name.001 created in the same run
        if m == n or not (m in ao or n.startswith(m + ".")):
            continue
        if other.get("insc") and all(other.get(k) == st.get(k) for k in key):
            return f"  !overlaps '{m}' exactly (duplicate from a re-run? vb.delete one)"
    return ""


def diff(a, b, scene=None, maxlines=40):
    """Compact text of what changed between two snapshots ('' if nothing)."""
    out = []
    sc = bpy.context.scene
    ao, bo = a["objs"], b["objs"]
    gen = {}  # generated game data: one line per asset instead of one per object
    for n in set(ao) | set(bo):
        g = (bo.get(n) or {}).get("gen") or (ao.get(n) or {}).get("gen")
        if g is None:
            continue
        c = gen.setdefault(g, [0, 0, 0])
        if n not in ao:
            c[0] += 1
        elif n not in bo:
            c[1] += 1
        elif ao[n] != bo[n]:
            c[2] += 1
    if gen:
        ao = {n: v for n, v in ao.items() if "gen" not in v and "gen" not in bo.get(n, {})}
        bo = {n: v for n, v in bo.items() if "gen" not in v and "gen" not in a["objs"].get(n, {})}
        for g, (p, m, ch) in sorted(gen.items()):
            if p or m or ch:
                out.append(f"~{g}.game: " + " ".join(x for x in (f"+{p}" if p else "", f"-{m}" if m else "",
                                                                    f"~{ch}" if ch else "") if x))
    added = [n for n in bo if n not in ao]
    removed = [n for n in ao if n not in bo]
    for n in added[:8]:
        ob = bpy.data.objects.get(n)
        out.append("+" + (obj_line(ob, sc) if ob else n) + _dup_note(n, bo, ao))
    if len(added) > 8:
        types = {}
        for n in added[8:]:
            t = bo[n]["t"]
            types[t] = types.get(t, 0) + 1
        out.append(f"+ ...{len(added) - 8} more objects (" + ", ".join(f"{t} x{c}" for t, c in types.items()) + f"): {added[8]} .. {added[-1]}")
    if removed:
        out.append("-" + ",".join(removed[:30]) + (f" +{len(removed) - 30} more" if len(removed) > 30 else ""))
    changed = 0
    for n in bo:
        if n in ao and ao[n] != bo[n]:
            changed += 1
            if changed > 25:
                continue
            ch = []
            for k in bo[n]:
                if ao[n].get(k) != bo[n].get(k):
                    f = _fmt_change(k, ao[n].get(k), bo[n].get(k))
                    if f:
                        ch.append(f)
            if ch:
                out.append(f"~{n} " + " ".join(ch))
    if changed > 25:
        out.append(f"~ ...{changed - 25} more objects changed")
    for attr, names in b["data"].items():
        old = a["data"].get(attr, set())
        if attr in ("meshes", "cameras", "lights", "curves") and len(names - old) == len(added):
            # implied by new objects; avoid noise
            pass
        else:
            plus = sorted(names - old)
            if plus:
                out.append(f"+{attr}:" + ",".join(plus[:15]) + (f"+{len(plus) - 15}" if len(plus) > 15 else ""))
        minus = old - names
        if attr in ("meshes", "cameras", "lights", "curves"):
            minus -= {ao[n].get("data") for n in removed}  # implied by the removed objects
        minus = sorted(minus)
        if minus:
            out.append(f"-{attr}:" + ",".join(minus[:15]) + (f"+{len(minus) - 15}" if len(minus) > 15 else ""))
    for k, v in b["trees"].items():
        if k in a["trees"] and a["trees"][k] != v:
            ov = a["trees"][k]
            if ov[:2] != v[:2]:
                out.append(f"~{k} nodes{ov[0]}->{v[0]} links{ov[1]}->{v[1]}")
            else:
                out.append(f"~{k} values")
    for k, v in b["settings"].items():
        if a["settings"].get(k) != v:
            out.append(f"~{k}:{a['settings'].get(k)}->{v}")
    for c, objs in b["colls"].items():
        if c in a["colls"] and a["colls"][c] != objs:
            plus = set(objs) - set(a["colls"][c]) - set(added)
            minus = set(a["colls"][c]) - set(objs) - set(removed)
            if not plus and not minus:
                continue
            s = f"~coll {c}"
            if plus:
                s += " +" + ",".join(sorted(plus)[:10])
            if minus:
                s += " -" + ",".join(sorted(minus)[:10])
            out.append(s)
    if b["scene"] != a["scene"]:
        out.append(f"~active scene {a['scene']}->{b['scene']}")
    if len(out) > maxlines:
        n = len(out) - maxlines
        out = out[:maxlines] + [f"... +{n} more changes"]
    return "\n".join(out)
