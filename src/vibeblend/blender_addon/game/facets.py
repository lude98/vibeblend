"""Content fingerprints per facet (geometry, UVs, arrangement, modifiers, materials, images, files).

Each function returns a 32-hex blake2b digest. Selection, hide state, node locations and other UI data are excluded,
so selecting or moving nodes never invalidates a step. Arrays are hashed as raw bytes (foreach_get + numpy)."""
import hashlib
import json
import os

import numpy as np

import bpy

from .. import compat
from . import ids, realize

# internal attributes that carry real data (topology); every other '.name' attribute is UI state
_INTERNAL_DATA = {".edge_verts", ".corner_vert", ".corner_edge"}
_ATTR = {  # data_type: (foreach property, dtype, components)
    "FLOAT": ("value", np.float32, 1), "INT": ("value", np.int32, 1), "BOOLEAN": ("value", np.bool_, 1),
    "INT8": ("value", np.int32, 1), "FLOAT_VECTOR": ("vector", np.float32, 3), "FLOAT2": ("vector", np.float32, 2),
    "FLOAT_COLOR": ("color", np.float32, 4), "BYTE_COLOR": ("color", np.float32, 4),
    "INT32_2D": ("value", np.int32, 2), "INT16_2D": ("value", np.int32, 2), "QUATERNION": ("value", np.float32, 4),
    "FLOAT4X4": ("value", np.float32, 16),
}
_RNA_SKIP = {"rna_type", "name", "show_expanded", "show_in_editmode", "show_on_cage", "is_override_data",
             "is_override_data_editable", "persistent_uid", "is_active", "use_pin_to_last", "execution_time",
             "location", "location_absolute", "width", "height", "dimensions", "select", "hide", "show_options",
             "show_preview", "show_texture", "is_active_output", "label", "color", "use_custom_color", "parent",
             "bl_idname", "bl_label", "bl_description", "bl_icon", "bl_static_type", "bl_width_default",
             "bl_width_min", "bl_width_max", "bl_height_default", "bl_height_min", "bl_height_max", "type",
             "internal_links", "inputs", "outputs", "is_registered_node_type", "warning_propagation",
             "color_tag", "debug_zone_body_lazy_function_graph", "debug_zone_lazy_function_graph",
             # ID bookkeeping (and 'original', which points back at the ID itself)
             "original", "id_data", "users", "session_uid", "is_evaluated", "tag", "is_runtime_data", "library",
             "library_weak_reference", "override_library", "preview", "asset_data", "name_full",
             "is_embedded_data", "is_missing", "is_library_indirect", "use_extra_user", "use_fake_user"}
_MAT_SETTINGS = ("blend_method", "surface_render_method", "use_backface_culling", "displacement_method",
                 "alpha_threshold", "use_transparency_overlap", "use_screen_refraction", "use_thickness_from_shadow")


def _h():
    return hashlib.blake2b(digest_size=16)


def _arr(coll, prop, dtype, comps):
    a = np.empty(len(coll) * comps, dtype=dtype)
    coll.foreach_get(prop, a)
    return a


def combine(*parts):
    """Hash of several digests / strings (order matters)."""
    h = _h()
    for p in parts:
        h.update(str(p).encode())
        h.update(b"\0")
    return h.hexdigest()


def _attr_bytes(a):
    spec = _ATTR.get(a.data_type)
    if spec:
        try:
            return _arr(a.data, *spec).tobytes()
        except (TypeError, RuntimeError, AttributeError):
            pass
    out = []
    for d in a.data:  # rare types (strings ...): slow but exact
        v = next((getattr(d, k) for k in ("value", "vector", "color") if hasattr(d, k)), None)
        out.append(tuple(v) if hasattr(v, "__len__") and not isinstance(v, str) else v)
    return repr(out).encode()


BIG = 200_000   # meshes with at least this many vertices keep their digest until their data changes
SAMPLE = 1024   # vertices re-read on every call (a second guard next to the depsgraph counter)
_GEN = {}       # mesh session_uid -> change counter (protect.on_depsgraph bumps it)
_DIGESTS = {}   # (session_uid, seams) -> (signature, digest)


def bump(session_uid):
    """The mesh changed (depsgraph update): its cached digest is void."""
    _GEN[session_uid] = _GEN.get(session_uid, 0) + 1


def _signature(me):
    n = len(me.vertices)
    v = me.vertices
    sample = tuple(tuple(v[i].co) for i in range(0, n, max(1, n // SAMPLE)))
    return _GEN.get(me.session_uid, 0), n, len(me.edges), len(me.loops), len(me.polygons), hash(sample)


def geometry(me, seams=True):
    """Positions, topology, seams, sharp flags, custom normals, material indices and other real attributes.
    seams=False: the shape without UV seams (for steps whose result seams cannot change).
    Dense meshes (BIG) are read once per change: vb.status on a 2M-triangle high would read them dozens of times."""
    if len(me.vertices) < BIG:
        return _geometry(me, seams)
    try:  # evaluate pending updates: protect.on_depsgraph bumps the counter of every mesh changed since
        bpy.context.view_layer.update()
    except Exception:
        pass
    key, sig = (me.session_uid, seams), _signature(me)
    hit = _DIGESTS.get(key)
    if hit is None or hit[0] != sig:
        if len(_DIGESTS) > 256:
            _DIGESTS.clear()
        hit = _DIGESTS[key] = (sig, _geometry(me, seams))
    return hit[1]


def _geometry(me, seams):
    h = _h()
    uv_names = {l.name for l in me.uv_layers}
    h.update(_arr(me.vertices, "co", np.float32, 3).tobytes())
    h.update(_arr(me.edges, "vertices", np.int32, 2).tobytes())
    h.update(_arr(me.loops, "vertex_index", np.int32, 1).tobytes())
    h.update(_arr(me.polygons, "loop_start", np.int32, 1).tobytes())
    h.update(_arr(me.polygons, "material_index", np.int32, 1).tobytes())
    if seams:
        try:
            h.update(_arr(me.edges, "use_seam", np.bool_, 1).tobytes())
        except (AttributeError, TypeError):
            pass
    for a in sorted(me.attributes, key=lambda a: a.name):
        n = a.name
        if n in uv_names or n in ("position", "uv_seam", ".uv_seam") or (n.startswith(".") and n not in _INTERNAL_DATA):
            continue  # seams are hashed above through use_seam (4.2 stores them as .uv_seam, 5.x as uv_seam)
        data = _attr_bytes(a)
        if a.data_type == "BOOLEAN" and not any(data):
            continue  # an all-False flag layer (sharp_edge, sharp_face...) means the same as none
        h.update(f"{n}|{a.domain}|{a.data_type}".encode())
        h.update(data)
    if me.has_custom_normals:
        normals = me.corner_normals if hasattr(me, "corner_normals") else me.loops
        h.update(_arr(normals, "vector" if hasattr(me, "corner_normals") else "normal", np.float32, 3).tobytes())
    return h.hexdigest()


def uv_layout(me, layer=None):
    """UV coordinates of one layer (or all) plus the corner -> vertex mapping they belong to."""
    h = _h()
    h.update(_arr(me.loops, "vertex_index", np.int32, 1).tobytes())
    layers = [me.uv_layers[layer]] if layer else list(me.uv_layers)
    for l in layers:
        h.update(l.name.encode())
        data = l.uv if hasattr(l, "uv") else l.data
        h.update(_arr(data, "vector" if hasattr(l, "uv") else "uv", np.float32, 2).tobytes())
    return h.hexdigest()


def arrangement(objs):
    """Hierarchy by uid, world matrices and instancing of objs."""
    h = _h()
    for o in sorted(objs, key=lambda o: ids.uid(o)):
        h.update(ids.uid(o).encode())
        h.update(str(ids.uid(o.parent) if o.parent else "-").encode())
        h.update(f"{o.parent_type}|{o.parent_bone}|{o.instance_type}".encode())
        if o.instance_collection:
            h.update(str(ids.uid(o.instance_collection)).encode())
        h.update(np.array([v for row in o.matrix_world for v in row], dtype=np.float64).tobytes())
    return h.hexdigest()


def armature(arm):
    """Bones of an armature: name, parent, rest matrix (6 places) and deform flag, sorted by name (poses are not part of it)."""
    rows = []
    for b in sorted(arm.bones, key=lambda b: b.name):
        m = [round(v, 6) + 0.0 for row in b.matrix_local for v in row]
        rows.append([b.name, b.parent.name if b.parent else None, m, bool(b.use_deform)])
    return combine(json.dumps(rows))


def weights(obj):
    """Vertex groups by index and, per vertex, its sorted (group, weight) pairs (5 places), plus the object an ARMATURE
    modifier deforms by."""
    names = [g.name for g in obj.vertex_groups]
    rows = [sorted((g.group, round(g.weight, 5)) for g in v.groups) for v in obj.data.vertices]
    arms = [(m.name, m.object.name if m.object else None) for m in obj.modifiers if m.type == "ARMATURE"]
    return combine(json.dumps([names, rows, arms]))


def action(act):
    """What an action animates: F-Curve paths and indices, keys (frame, value, handles, interpolation), frame range and
    cyclic flag."""
    rows = []
    for fc in sorted(compat.action_fcurves(act), key=lambda f: (f.data_path, f.array_index)):
        keys = [[round(k.co.x, 5), round(k.co.y, 6), k.interpolation,
                 [round(v, 5) for v in (*k.handle_left, *k.handle_right)]] for k in fc.keyframe_points]
        rows.append([fc.data_path, fc.array_index, keys])
    fr = [round(v, 5) for v in act.frame_range]
    return combine(json.dumps([rows, fr, bool(act.use_cyclic)]))


def _referenced(o, seen):
    """An object a modifier or node reads (boolean cutter, Object Info, Collection Info): its shape, its own stack and
    its placement relative to the reading object (seen['__owner__']), so editing the bolt or moving the cutter makes
    the step stale."""
    key = "OB:" + o.name_full
    if key in seen:
        return seen[key] or "cycle:" + key
    seen[key] = None
    parts = [o.type]
    if o.type == "MESH" and o.data is not None:
        parts.append(geometry(o.data, seams=False))
    elif o.data is not None:
        parts.append(type(o.data).__name__ + ":" + o.data.name_full)
    parts.append(repr([(m.type, _rna(m, seen)) for m in o.modifiers]))
    owner = seen.get("__owner__")
    mw = o.matrix_world if owner is None else owner.matrix_world.inverted_safe() @ o.matrix_world
    parts.append(repr([round(x, 6) + 0.0 for r in mw for x in r]))
    d = seen[key] = combine(*parts)
    return d


def _value(v, seen):
    if isinstance(v, bpy.types.ID):
        if isinstance(v, bpy.types.Object):
            return ("ID", "Object", ids.uid(v), _referenced(v, seen))
        if isinstance(v, bpy.types.Collection):
            return ("ID", "Collection", ids.uid(v),
                    tuple(_referenced(o, seen) for o in sorted(v.all_objects, key=lambda o: o.name_full)))
        if isinstance(v, bpy.types.NodeTree):
            return ("NT", node_tree(v, seen))
        if isinstance(v, bpy.types.Image):
            return ("IM", image(v))
        if isinstance(v, bpy.types.Material):
            return ("MA", material(v, seen))
        return ("ID", type(v).__name__, v.name)
    if hasattr(v, "__len__") and not isinstance(v, str):
        try:
            return tuple(_value(x, seen) for x in v)
        except TypeError:
            return repr(v)
    if isinstance(v, bpy.types.bpy_struct):
        return None  # nested structs are covered by their own facet
    return v


# custom props exporters leave on nodes: the glTF exporter of Blender 4.2 marks every exported image node 'used' and
# keeps the mark (the material looked edited by hand after vb.export_game(engine='godot'))
_NODE_SCRATCH = ("used",)


def _rna(struct, seen, skip=()):
    out = []
    for p in struct.bl_rna.properties:
        k = p.identifier
        if k in _RNA_SKIP or k in skip or p.type == "COLLECTION":
            continue
        try:
            out.append((k, _value(getattr(struct, k), seen)))
        except Exception:
            continue
    try:  # ID properties (geometry-nodes modifier inputs, custom props)
        scratch = _NODE_SCRATCH if isinstance(struct, bpy.types.Node) else ()
        for k in sorted(struct.keys()):
            if not k.startswith(("vb_", "_RNA_UI")) and k not in scratch:
                out.append(("[" + k + "]", _value(struct[k], seen)))
    except (TypeError, AttributeError):
        pass
    return out


def mod_key(mod):
    """Stable key of a modifier: persistent_uid (4.2+) or name|type."""
    pu = getattr(mod, "persistent_uid", None)
    return str(pu) if pu else f"{mod.name}|{mod.type}"


def modifiers(obj, exclude=()):
    """Stack order, type, enable flags and all parameters (node groups by content, referenced objects by shape, stack
    and placement relative to obj), and the collections instanced by empties below a mesh (realize.py)."""
    rows, seen = [], {"__owner__": obj}
    for m in obj.modifiers:
        if mod_key(m) in exclude:
            continue
        rows.append((m.type, _rna(m, seen)))
    if obj.type == "MESH":  # collections instanced by empties below the part are baked and exported with it
        inv = obj.matrix_world.inverted_safe()
        for c in realize.collection_instances(obj):
            rows.append(("COLLECTION_INSTANCE", _value(c.instance_collection, seen),
                         [round(x, 6) + 0.0 for r in inv @ c.matrix_world for x in r]))
    return combine(repr(rows))


def node_tree(nt, seen=None):
    """Nodes, properties, unlinked socket values and links of a node tree (nested groups by content)."""
    seen = {} if seen is None else seen
    key = nt.name_full if hasattr(nt, "name_full") else nt.name
    if key in seen:
        return seen[key] or "cycle:" + key
    seen[key] = None
    rows = []
    for n in sorted(nt.nodes, key=lambda n: n.name):
        ins = [(s.identifier, _value(s.default_value, seen)) for s in n.inputs
               if not s.is_linked and hasattr(s, "default_value")]
        rows.append((n.name, n.bl_idname, _rna(n, seen), ins))
    links = sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier,
                    l.is_muted) for l in nt.links)
    iface = []
    if hasattr(nt, "interface"):
        for it in nt.interface.items_tree:
            iface.append((getattr(it, "in_out", ""), getattr(it, "socket_type", ""), it.name,
                          _value(getattr(it, "default_value", None), seen)))
    d = combine(repr(rows), repr(links), repr(iface))
    seen[key] = d
    return d


def material(mat, seen=None):
    """Material nodes, links, values, nested groups, images (by content) and surface settings."""
    seen = {} if seen is None else seen
    parts = [repr([(k, getattr(mat, k, None)) for k in _MAT_SETTINGS])]
    if mat.use_nodes and mat.node_tree:
        parts.append(node_tree(mat.node_tree, seen))
    return combine(*parts)


_FILE_CACHE = {}
UNCAPTURED = []  # inputs hashed without their content (a missing file): the step run reports them (spec 13)


def array(a):
    """Content hash of a numpy array (dtype, shape and bytes)."""
    a = np.ascontiguousarray(a)
    h = _h()
    h.update(f"{a.dtype.str}{a.shape}".encode())
    h.update(a.tobytes())
    return h.hexdigest()


def file(path):
    """Content hash of a file (cached by path, size and mtime)."""
    st = os.stat(path)
    key = (os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns)
    d = _FILE_CACHE.get(key)
    if d is None:
        h = _h()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        d = _FILE_CACHE[key] = h.hexdigest()
    return d


def image(img):
    """Pixels if unsaved/generated (is_dirty counts), packed bytes, else the file's content hash; plus colour space."""
    head = f"{img.colorspace_settings.name}|{img.alpha_mode}|{img.source}"
    if img.is_dirty or (img.source == "GENERATED" and not img.packed_file) or img.source == "VIEWER":
        if img.source == "GENERATED" and not img.is_dirty:
            return combine(head, tuple(img.generated_color), tuple(img.size), img.generated_type)
        px = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(px)
        h = _h()
        h.update(head.encode())
        h.update(px.tobytes())
        return h.hexdigest()
    if img.packed_file:
        h = _h()
        h.update(head.encode())
        h.update(bytes(img.packed_file.data))
        return h.hexdigest()
    p = bpy.path.abspath(img.filepath, library=img.library)
    if img.source == "TILED":  # the tiles' contents: the folder moves with the ledger on save
        gone = [t.number for t in img.tiles if not os.path.isfile(p.replace("<UDIM>", str(t.number)))]
        if gone:
            UNCAPTURED.append(f"image {img.name!r}: tile {', '.join(map(str, gone[:3]))} of {img.filepath} not found")
        return combine(head, *(f"{t.number}:" + (file(p.replace("<UDIM>", str(t.number)))
                                                 if t.number not in gone else "missing") for t in img.tiles))
    if not os.path.isfile(p):
        UNCAPTURED.append(f"image {img.name!r}: {img.filepath or 'no file path'} not found")
        return combine(head, img.filepath, "missing")
    return combine(head, file(p))
