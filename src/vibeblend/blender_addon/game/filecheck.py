"""Read normals and tangents straight from exported files and compare them with the mesh (spec 17).

FBX (Blender's own parser): data per corner in loop order, mesh-local, Blender axes; the binormal carries the
bitangent sign (binormal = sign * normal x tangent). GLB (JSON + binary chunk): data per glTF vertex, y-up
(x, z, -y), V flipped; TANGENT.w is the bitangent sign. Measured on Blender 5.2: FBX 0 deg, GLB < 0.1 deg normals and
< 1 deg tangents (the glTF exporter averages tangents of merged vertices). Corners with the same position, UV
and normal but different tangents become separate glTF vertices, so a file vertex is compared with its best
corner: the best normal first, among those the best tangent."""
import json
import struct

import numpy as np

YUP = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=np.float64)  # Blender z-up -> glTF y-up
_IDX = {b"Normals": b"NormalsIndex", b"Tangents": b"TangentsIndex", b"Binormals": b"BinormalsIndex", b"UV": b"UVIndex"}


# ------------------------------------------------------------------ FBX
def _child(e, name):
    return next((c for c in e.elems if c.id == name), None)


def _fbx_root(path):
    import io_scene_fbx.parse_fbx as pf
    root, _version = pf.parse(path)
    return root


def fbx_models(path):
    """[(model name, 'Mesh'|'Null'|...)] of an FBX file."""
    objs = _child(_fbx_root(path), b"Objects")
    out = []
    for m in objs.elems:
        if m.id == b"Model":
            out.append((m.props[1].split(b"\x00")[0].decode("utf-8", "replace"), m.props[2].decode("utf-8", "replace")))
    return out


FBX_TICKS_PER_S = 46186158000


def _fbx_name(e):
    return e.props[1].split(b"\x00")[0].decode("utf-8", "replace")


def _fbx_props(e):
    """{property name: values after the 4 descriptor fields} of an element's Properties70."""
    p = _child(e, b"Properties70")
    return {} if p is None else {c.props[0]: c.props[4:] for c in p.elems if c.id == b"P" and len(c.props) > 4}


def fbx_skeleton(path):
    """What an FBX says about its skeleton: the file's unit scale, per Model node its type, parent (None under the
    scene root) and Lcl Scaling, per take (AnimationStack) its length in seconds and the number of skin clusters that
    hold vertices."""
    root = _fbx_root(path)
    objs = _child(root, b"Objects")
    glob = _child(root, b"GlobalSettings")
    unit = float((_fbx_props(glob).get(b"UnitScaleFactor") or [1.0])[0]) if glob is not None else 1.0
    names, nodes, takes, clusters = {}, {}, {}, 0
    for e in objs.elems:
        if e.id == b"Model":
            names[e.props[0]] = _fbx_name(e)
            sc = _fbx_props(e).get(b"Lcl Scaling") or (1.0, 1.0, 1.0)
            nodes[_fbx_name(e)] = {"type": e.props[2].decode("utf-8", "replace"), "parent": None,
                                   "scale": tuple(float(v) for v in sc[:3])}
        elif e.id == b"AnimationStack":
            pr = _fbx_props(e)
            start, stop = (pr.get(b"LocalStart") or [0])[0], (pr.get(b"LocalStop") or [0])[0]
            takes[_fbx_name(e)] = (stop - start) / FBX_TICKS_PER_S
        elif e.id == b"Deformer" and len(e.props) > 2 and e.props[2] == b"Cluster":
            idx = _child(e, b"Indexes")   # the exporter writes an empty cluster for a bone without weights
            clusters += 1 if idx is not None and len(idx.props[0]) else 0
    conns = _child(root, b"Connections")
    for c in (conns.elems if conns is not None else []):
        if c.id == b"C" and c.props[0] == b"OO" and c.props[1] in names and c.props[2] in names:
            nodes[names[c.props[1]]]["parent"] = names[c.props[2]]
    return {"unit_scale": unit, "nodes": nodes, "takes": takes, "clusters": clusters}


def _fbx_layer(g, layer, key, vi):
    lay = _child(g, layer)
    if lay is None or _child(lay, key) is None:
        return None
    width = 2 if key == b"UV" else 3
    arr = np.array(_child(lay, key).props[0], dtype=np.float64).reshape(-1, width)
    ref = _child(lay, b"ReferenceInformationType")
    if ref is not None and ref.props[0] == b"IndexToDirect" and _child(lay, _IDX[key]) is not None:
        arr = arr[np.array(_child(lay, _IDX[key]).props[0], dtype=np.int64)]
    mapping = _child(lay, b"MappingInformationType")
    if mapping is not None and mapping.props[0] in (b"ByVertice", b"ByVertex"):
        arr = arr[vi]
    return arr


def fbx_corners(path):
    """{geometry name: {'pos', 'n', 't', 'b', 'uv'}} per corner (mesh-local, Blender axes)."""
    objs = _child(_fbx_root(path), b"Objects")
    out = {}
    for g in objs.elems:
        if g.id != b"Geometry":
            continue
        name = g.props[1].split(b"\x00")[0].decode("utf-8", "replace")
        verts = np.array(_child(g, b"Vertices").props[0], dtype=np.float64).reshape(-1, 3)
        pvi = np.array(_child(g, b"PolygonVertexIndex").props[0], dtype=np.int64)
        vi = np.where(pvi < 0, -pvi - 1, pvi)
        rec = {"pos": verts[vi]}
        for layer, key, k in ((b"LayerElementNormal", b"Normals", "n"), (b"LayerElementTangent", b"Tangents", "t"),
                              (b"LayerElementBinormal", b"Binormals", "b"), (b"LayerElementUV", b"UV", "uv")):
            rec[k] = _fbx_layer(g, layer, key, vi)
        out[name] = rec
    return out


# ------------------------------------------------------------------ GLB
def _glb(path):
    with open(path, "rb") as f:
        raw = f.read()
    magic, _ver, _length = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF":
        raise ValueError(f"{path}: not a GLB file")
    jlen = struct.unpack_from("<I", raw, 12)[0]
    js = json.loads(raw[20:20 + jlen])
    off = 20 + jlen
    return js, raw, (off + 8 if off < len(raw) else None)


def glb_json(path):
    return _glb(path)[0]


def _accessor(js, raw, binoff, i):
    a = js["accessors"][i]
    bv = js["bufferViews"][a["bufferView"]]
    n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[a["type"]]
    dt = np.dtype({5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8, 5120: np.int8,
                   5122: np.int16}[a["componentType"]])
    stride = bv.get("byteStride")
    if stride and stride != n * dt.itemsize:
        raise ValueError("interleaved glTF buffers are not supported")
    arr = np.frombuffer(raw, dtype=dt, count=a["count"] * n, offset=binoff + bv.get("byteOffset", 0) + a.get("byteOffset", 0))
    return arr.reshape(-1, n).astype(np.float64) if n > 1 else arr.astype(np.int64)


def glb_corners(path):
    """{mesh name: {'pos', 'n', 't' (xyzw), 'uv'}} per glTF vertex (all primitives of a mesh concatenated)."""
    js, raw, binoff = _glb(path)
    out = {}
    for m in js.get("meshes", []):
        parts = {"pos": [], "n": [], "t": [], "uv": []}
        for p in m["primitives"]:
            at = p["attributes"]
            for k, attr in (("pos", "POSITION"), ("n", "NORMAL"), ("t", "TANGENT"), ("uv", "TEXCOORD_0")):
                if attr in at:
                    parts[k].append(_accessor(js, raw, binoff, at[attr]))
        out[m["name"]] = {k: (np.concatenate(v) if v else None) for k, v in parts.items()}
    return out


def glb_indices(path):
    """{mesh name: [index array per primitive]} of a GLB (the index buffers an importer reads; primitives without
    indices are left out)."""
    js, raw, binoff = _glb(path)
    return {m["name"]: [_accessor(js, raw, binoff, p["indices"]) for p in m["primitives"] if "indices" in p]
            for m in js.get("meshes", [])}


NEUTRAL_JOINT = "neutral_bone"


def glb_skins(path):
    """Skin of a GLB (the first one): joint names, parent per joint (None for the top joint), the most influences
    any vertex of the skinned meshes has (weights above 1e-6) and the number of vertices without any weight."""
    js, raw, binoff = _glb(path)
    nodes = js.get("nodes", [])
    skins = js.get("skins", [])
    if not skins:
        return {"joints": [], "parents": {}, "max_influences": 0, "unweighted": 0}
    joints = skins[0]["joints"]
    parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}
    names = {j: nodes[j]["name"] for j in joints}
    parents = {names[j]: (names.get(parent.get(j))) for j in joints}
    most, bare = 0, 0
    for n in nodes:
        if n.get("skin") != 0 or "mesh" not in n:
            continue
        for p in js["meshes"][n["mesh"]]["primitives"]:
            at = p["attributes"]
            if "WEIGHTS_0" not in at:
                bare += int(js["accessors"][at["POSITION"]]["count"])
                continue
            sets = sorted(k[8:] for k in at if k.startswith("WEIGHTS_"))
            w = np.concatenate([_accessor(js, raw, binoff, at["WEIGHTS_" + k]) for k in sets], axis=1)
            j = np.concatenate([_accessor(js, raw, binoff, at["JOINTS_" + k]) for k in sets], axis=1).astype(np.int64)
            # the glTF exporter binds a vertex without any weight to a filler joint
            real = np.isin(j, [i for i, jn in enumerate(joints) if names[jn] != NEUTRAL_JOINT])
            used = ((w > 1e-6) & real).sum(axis=1)
            most = max(most, int(used.max()) if len(used) else 0)
            bare += int((used == 0).sum())
    return {"joints": [names[j] for j in joints], "parents": parents, "max_influences": most, "unweighted": bare}


def glb_animations(path):
    """{animation name: {'duration': longest sampler input in seconds, 'targets': [animated node names]}}."""
    js = _glb(path)[0]
    nodes = js.get("nodes", [])
    out = {}
    for i, a in enumerate(js.get("animations", [])):
        dur = max((js["accessors"][s["input"]]["max"][0] for s in a["samplers"]), default=0.0)
        targets = sorted({nodes[c["target"]["node"]]["name"] for c in a["channels"] if "node" in c["target"]})
        out[a.get("name") or f"animation{i}"] = {"duration": float(dur), "targets": targets}
    return out


# ------------------------------------------------------------------ comparison
def mesh_corners(me, uvmap="UVMap"):
    """Corner data of a Blender mesh with MikkTSpace tangents (what the exporters write)."""
    me.calc_tangents(uvmap=uvmap)
    n = len(me.loops)

    def get(attr, width, dtype=np.float64):
        a = np.empty(n * width, dtype=dtype)
        me.loops.foreach_get(attr, a)
        return a.reshape(-1, width) if width > 1 else a

    vi = get("vertex_index", 1, np.int64)
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    uv = np.empty(n * 2, dtype=np.float64)
    me.uv_layers[uvmap].data.foreach_get("uv", uv)
    rec = {"pos": co.reshape(-1, 3)[vi], "n": get("normal", 3), "t": get("tangent", 3),
           "sign": get("bitangent_sign", 1), "uv": uv.reshape(-1, 2)}
    me.free_tangents()
    return rec


def _angles(a, b):
    na = np.linalg.norm(a, axis=1)
    nb = np.linalg.norm(b, axis=1)
    c = np.einsum("ij,ij->i", a, b) / np.maximum(na * nb, 1e-12)
    return np.degrees(np.arccos(np.clip(c, -1.0, 1.0)))


MATCH_TOL = 1e-4  # metres and UV units: a file vertex matches the corners this close
ZERO_T = 1e-6     # MikkTSpace leaves a zero tangent where a corner has none (a sliver triangle of a LOD)


def _tangent_angles(t_file, t_ref):
    """Angles between tangents; no tangent on both sides is equal (0), on one side a difference (90)."""
    zf = np.linalg.norm(t_file, axis=1) < ZERO_T
    zr = np.linalg.norm(t_ref, axis=1) < ZERO_T
    ang = _angles(t_file, t_ref)
    ang[zf & zr] = 0.0
    ang[zf ^ zr] = 90.0
    return ang


def _tangent_check(t_file, t_ref, sign_file, sign_ref):
    """(worst tangent angle, flipped bitangent signs). A corner without a tangent on both sides is equal (the angle
    between two zero vectors is no 90 deg, the sign of zero no flip); one-sided it stays a difference."""
    both = (np.linalg.norm(t_file, axis=1) < ZERO_T) & (np.linalg.norm(t_ref, axis=1) < ZERO_T)
    ang = _tangent_angles(t_file, t_ref)
    return (float(ang.max()) if len(ang) else 0.0), int(((sign_file != sign_ref) & ~both).sum())


NORMAL_TIE_DEG = 0.5  # corners whose normals are this close to the best one count as equally good


def _best_corner(j, ks, data, rn, rt, sign):
    """The corner a file vertex stands for: the best normal, among equally good normals the best tangent and sign."""
    ks = np.array(ks)
    na = _angles(np.repeat(data["n"][j:j + 1], len(ks), axis=0), rn[ks])
    ks = ks[na <= na.min() + NORMAL_TIE_DEG]
    if len(ks) == 1 or data.get("t") is None:
        return int(ks[0])
    tf = np.repeat(data["t"][j:j + 1, :3], len(ks), axis=0)
    ta = _tangent_angles(tf, rt[ks]) + 180.0 * (np.sign(data["t"][j, 3]) != sign[ks])
    return int(ks[int(np.argmin(ta))])


def compare(me, data, axis=None, per="corner"):
    """Worst normal/tangent angle (degrees), bitangent-sign errors and unmatched elements between mesh me and file
    data. per='corner': FBX (same corner order); per='vertex': GLB (matched by position + UV, then _best_corner)."""
    ref = mesh_corners(me)
    rot = np.eye(3) if axis is None else axis
    rn, rt, rpos = ref["n"] @ rot.T, ref["t"] @ rot.T, ref["pos"] @ rot.T
    if per == "corner":
        if data["n"] is None or len(data["n"]) != len(rn):
            return {"normal_deg": 180.0, "tangent_deg": 180.0, "sign_errors": len(rn), "unmatched": len(rn)}
        nd = float(_angles(data["n"], rn).max()) if len(rn) else 0.0
        if data.get("t") is None:
            return {"normal_deg": nd, "tangent_deg": 180.0, "sign_errors": 0, "unmatched": 0}
        sign = np.sign(np.einsum("ij,ij->i", data["b"], np.cross(data["n"], data["t"]))) if data.get("b") is not None \
            else ref["sign"]
        td, flips = _tangent_check(data["t"], rt, sign, ref["sign"])
        return {"normal_deg": nd, "tangent_deg": td, "sign_errors": flips, "unmatched": 0}
    uv = ref["uv"].copy()
    uv[:, 1] = 1.0 - uv[:, 1]
    # match by position and UV within MATCH_TOL (not by rounded keys: a float32 value at a rounding boundary, such as
    # the exporter's 1 - v, would land in the next key)
    from mathutils import Vector
    from mathutils.kdtree import KDTree
    kd = KDTree(len(rpos))
    for i, p in enumerate(rpos):
        kd.insert(Vector(p), i)
    kd.balance()
    best, unmatched = [], 0
    for j in range(len(data["pos"])):
        ks = [c for _co, c, _d in kd.find_range(Vector(data["pos"][j]), MATCH_TOL)
              if np.abs(uv[c] - data["uv"][j]).max() <= MATCH_TOL]
        if not ks:
            unmatched += 1
            best.append(-1)
            continue
        best.append(_best_corner(j, sorted(ks), data, rn, rt, ref["sign"]))
    best = np.array(best)
    ok = best >= 0
    if not ok.any():
        return {"normal_deg": 180.0, "tangent_deg": 180.0, "sign_errors": 0, "unmatched": unmatched}
    nd = float(_angles(data["n"][ok], rn[best[ok]]).max())
    if data.get("t") is None:
        return {"normal_deg": nd, "tangent_deg": 180.0, "sign_errors": 0, "unmatched": unmatched}
    td, sign_err = _tangent_check(data["t"][ok, :3], rt[best[ok]], np.sign(data["t"][ok, 3]), ref["sign"][best[ok]])
    return {"normal_deg": nd, "tangent_deg": td, "sign_errors": sign_err, "unmatched": unmatched}
