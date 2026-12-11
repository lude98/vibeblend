"""Live API lookup against the *running* Blender (always matches the installed version).

Queries:
  Object                     struct summary (props + funcs), compact
  Object.location            one property in detail
  Object.loc* / Object ?shad filter members by glob / substring
  bpy.ops.mesh.primitive_cube_add | mesh.primitive_cube_add   operator params
  ShaderNodeBsdfPrincipled | BsdfPrincipled | Principled   node sockets + props
  modifier BEVEL / BEVEL     modifier type -> BevelModifier
  ?bevel                     search types / ops / props
  RenderSettings.engine      enum items
"""
import difflib
import fnmatch

import bpy

from .fmt import num, vec

_PTYPE = {"BOOLEAN": "bool", "INT": "int", "FLOAT": "float", "STRING": "str", "ENUM": "enum", "POINTER": "->", "COLLECTION": "[]"}

NODE_ALIASES = {
    "principled": "ShaderNodeBsdfPrincipled", "bsdf": "ShaderNodeBsdfPrincipled",
    "colorramp": "ShaderNodeValToRGB", "ramp": "ShaderNodeValToRGB",
    "output": "ShaderNodeOutputMaterial", "materialoutput": "ShaderNodeOutputMaterial",
    "imagetexture": "ShaderNodeTexImage", "image": "ShaderNodeTexImage",
    "noise": "ShaderNodeTexNoise", "voronoi": "ShaderNodeTexVoronoi", "wave": "ShaderNodeTexWave",
    "mapping": "ShaderNodeMapping", "texcoord": "ShaderNodeTexCoord", "texturecoordinate": "ShaderNodeTexCoord",
    "bump": "ShaderNodeBump", "normalmap": "ShaderNodeNormalMap", "emission": "ShaderNodeEmission",
    "mixshader": "ShaderNodeMixShader", "mix": "ShaderNodeMix", "math": "ShaderNodeMath", "vectormath": "ShaderNodeVectorMath",
    "maprange": "ShaderNodeMapRange", "background": "ShaderNodeBackground", "worldoutput": "ShaderNodeOutputWorld",
    "groupinput": "NodeGroupInput", "groupoutput": "NodeGroupOutput", "frame": "NodeFrame", "reroute": "NodeReroute",
    "setposition": "GeometryNodeSetPosition", "meshgrid": "GeometryNodeMeshGrid", "grid": "GeometryNodeMeshGrid",
    "instanceonpoints": "GeometryNodeInstanceOnPoints", "distributepointsonfaces": "GeometryNodeDistributePointsOnFaces",
    "joingeometry": "GeometryNodeJoinGeometry", "transform": "GeometryNodeTransform", "position": "GeometryNodeInputPosition",
    "objectinfo": "GeometryNodeObjectInfo", "setmaterial": "GeometryNodeSetMaterial", "realize": "GeometryNodeRealizeInstances",
    "randomvalue": "FunctionNodeRandomValue", "random": "FunctionNodeRandomValue", "compare": "FunctionNodeCompare",
    "combinexyz": "ShaderNodeCombineXYZ", "separatexyz": "ShaderNodeSeparateXYZ", "index": "GeometryNodeInputIndex",
    "meshtocurve": "GeometryNodeMeshToCurve", "curvetomesh": "GeometryNodeCurveToMesh", "curvecircle": "GeometryNodeCurvePrimitiveCircle",
    "cube": "GeometryNodeMeshCube", "uvsphere": "GeometryNodeMeshUVSphere", "icosphere": "GeometryNodeMeshIcoSphere",
    "cylinder": "GeometryNodeMeshCylinder", "cone": "GeometryNodeMeshCone", "line": "GeometryNodeMeshLine",
    "extrude": "GeometryNodeExtrudeMesh", "subdivisionsurface": "GeometryNodeSubdivisionSurface",
    "rotateinstances": "GeometryNodeRotateInstances", "scaleinstances": "GeometryNodeScaleInstances",
    "sceneinfo": "GeometryNodeInputSceneTime", "scenetime": "GeometryNodeInputSceneTime",
    "glare": "CompositorNodeGlare", "renderlayers": "CompositorNodeRLayers", "viewer": "CompositorNodeViewer",
}

_TREE_FOR_PREFIX = (("ShaderNode", "ShaderNodeTree"), ("GeometryNode", "GeometryNodeTree"), ("FunctionNode", "GeometryNodeTree"),
                    ("CompositorNode", "CompositorNodeTree"), ("TextureNode", "TextureNodeTree"), ("Node", "GeometryNodeTree"))

_tmp_trees = {}


def _tmp_tree(kind):
    t = _tmp_trees.get(kind)
    try:
        if t is not None and t.name in bpy.data.node_groups:
            return t
    except ReferenceError:
        pass
    t = bpy.data.node_groups.new(".vb_probe_" + kind, kind)
    t.use_fake_user = False
    _tmp_trees[kind] = t
    return t


def probe_node(idname, tree_kind=None):
    """Create a temporary node to read its real sockets/defaults. Returns (node, tree) – caller must remove."""
    kinds = [tree_kind] if tree_kind else [k for p, k in _TREE_FOR_PREFIX if idname.startswith(p)] + ["ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree"]
    for k in kinds:
        tree = _tmp_tree(k)
        try:
            return tree.nodes.new(idname), tree
        except Exception:
            continue
    return None, None


def cleanup():
    for k, t in list(_tmp_trees.items()):
        try:
            bpy.data.node_groups.remove(t)
        except Exception:
            pass
    _tmp_trees.clear()


def node_idnames():
    return [n for n in dir(bpy.types) if any(n.startswith(p) for p, _ in _TREE_FOR_PREFIX)
            and getattr(getattr(bpy.types, n), "bl_rna", None) is not None
            and issubclass(getattr(bpy.types, n), bpy.types.Node)]


def resolve_node_type(name, tree_kind=None):
    """'Principled' / 'TexNoise' / 'ShaderNodeTexNoise' -> bl_idname or None."""
    if hasattr(bpy.types, name) and isinstance(getattr(bpy.types, name), type) and issubclass(getattr(bpy.types, name), bpy.types.Node):
        return name
    key = name.replace(" ", "").replace("_", "").lower()
    if key in NODE_ALIASES:
        return NODE_ALIASES[key]
    prefixes = {"ShaderNodeTree": ("ShaderNode", "Node"), "GeometryNodeTree": ("GeometryNode", "FunctionNode", "ShaderNode", "Node"),
                "CompositorNodeTree": ("CompositorNode", "ShaderNode", "Node"), "TextureNodeTree": ("TextureNode", "Node")}
    for p in prefixes.get(tree_kind, ("ShaderNode", "GeometryNode", "FunctionNode", "CompositorNode", "Node")):
        cand = p + name.replace(" ", "")
        t = getattr(bpy.types, cand, None)
        if t is not None and getattr(t, "bl_rna", None) is not None:
            return cand
    # match by UI name ("Principled BSDF", "Color Ramp", "Set Position")
    for idn in node_idnames():
        t = getattr(bpy.types, idn)
        ui = getattr(t.bl_rna, "name", "") or ""
        if ui.replace(" ", "").lower() == key:
            return idn
    return None


def _prop_sig(p, short=False):
    t = _PTYPE.get(p.type, p.type.lower())
    if p.type == "POINTER":
        t = "->" + (p.fixed_type.identifier if p.fixed_type else "?")
    elif p.type == "COLLECTION":
        t = "[" + (p.fixed_type.identifier if p.fixed_type else "?") + "]"
    elif p.type == "ENUM":
        try:
            items = [e.identifier for e in p.enum_items]
        except Exception:
            items = []
        if items:
            shown = items if len(items) <= (6 if short else 40) else items[: (5 if short else 38)] + [f"+{len(items) - (5 if short else 38)}"]
            t = ("{" if p.is_enum_flag else "") + "|".join(shown) + ("}" if p.is_enum_flag else "")
        else:
            t = "enum(dynamic)"
    elif getattr(p, "array_length", 0):
        t += f"[{p.array_length}]"
    if p.type in ("FLOAT", "INT") and not short:
        try:
            if getattr(p, "array_length", 0):
                t += "=" + vec(p.default_array)
            else:
                t += "=" + num(p.default)
            lo, hi = p.hard_min, p.hard_max
            if (abs(lo) < 1e6 or abs(hi) < 1e6) and not (lo == 0 and hi > 1e6):
                t += f" [{num(lo) if abs(lo) < 1e6 else '-inf'}..{num(hi) if abs(hi) < 1e6 else 'inf'}]"
        except Exception:
            pass
    elif p.type == "BOOLEAN" and not short and not getattr(p, "array_length", 0):
        t += "=" + ("1" if p.default else "0")
    elif p.type == "ENUM" and not short and not p.is_enum_flag:
        try:
            if p.default:
                t += f" ={p.default}"
        except Exception:
            pass
    if p.is_readonly:
        t += " (ro)"
    return t


def struct_doc(t, flt=None, limit=80):
    rna = t.bl_rna
    base = rna.base.identifier if rna.base else None
    lines = [f"{rna.identifier}" + (f"({base})" if base else "") + (f": {rna.description}" if rna.description else "")]
    base_props = set(p.identifier for p in rna.base.properties) if rna.base else set()
    base_funcs = set(f.identifier for f in rna.base.functions) if rna.base else set()
    props = [p for p in rna.properties if p.identifier != "rna_type" and (flt or p.identifier not in base_props)]
    funcs = [f for f in rna.functions if flt or f.identifier not in base_funcs]
    if flt:
        props = [p for p in props if _flt(p.identifier, p.description, flt)]
        funcs = [f for f in funcs if _flt(f.identifier, f.description, flt)]
    n = 0
    for p in props:
        if n >= limit:
            lines.append(f"... +{len(props) - n} props (filter: '{rna.identifier} ?word' or '.pat*')")
            break
        lines.append(f" {p.identifier}: {_prop_sig(p, short=not flt and len(props) > 40)}")
        n += 1
    for f in funcs[: max(10, limit - n)]:
        args = []
        ret = []
        for prm in f.parameters:
            if prm.is_output:
                ret.append(prm.identifier)
            else:
                args.append(prm.identifier + ("" if prm.is_required else "=…"))
        lines.append(f" {f.identifier}({', '.join(args)})" + (f" -> {', '.join(ret)}" if ret else ""))
    if base_props and not flt:
        lines.append(f" (+{len(base_props)} inherited from {base})")
    return "\n".join(lines)


def _flt(ident, desc, flt):
    if flt.startswith("?"):
        w = flt[1:].lower()
        return w in ident.lower() or w in (desc or "").lower()
    return fnmatch.fnmatch(ident, flt)


def prop_doc(t, pid):
    rna = t.bl_rna
    p = rna.properties.get(pid)
    if p is None:
        f = rna.functions.get(pid)
        if f is not None:
            lines = [f"{rna.identifier}.{f.identifier}(): {f.description}"]
            for prm in f.parameters:
                lines.append(f" {'->' if prm.is_output else ''}{prm.identifier}: {_prop_sig(prm)}{'' if prm.is_required or prm.is_output else ' (optional)'} {prm.description}".rstrip())
            return "\n".join(lines)
        cands = [x.identifier for x in rna.properties] + [x.identifier for x in rna.functions]
        c = difflib.get_close_matches(pid, cands, 5, 0.5)
        return f"{rna.identifier} has no '{pid}'" + (f". did you mean: {', '.join(c)}" if c else "")
    s = f"{rna.identifier}.{pid}: {_prop_sig(p)}"
    if p.subtype and p.subtype != "NONE":
        s += f" subtype={p.subtype}"
    if p.description:
        s += f"\n {p.description}"
    if p.type == "ENUM" and rna.identifier == "RenderSettings" and pid == "engine":
        engines = ["BLENDER_EEVEE_NEXT" if (4, 2, 0) <= bpy.app.version < (5, 0, 0) else "BLENDER_EEVEE", "BLENDER_WORKBENCH"]
        engines += [c.bl_idname for c in bpy.types.RenderEngine.__subclasses__() if getattr(c, "bl_idname", None)]
        s += "\n items: " + ", ".join(dict.fromkeys(engines))
    elif p.type == "ENUM":
        try:
            s += "\n items: " + ", ".join(f"{e.identifier}" + (f"({e.name})" if e.name and e.name.upper().replace(' ', '_') != e.identifier else "") for e in p.enum_items)
        except Exception:
            pass
    return s


def op_doc(path):
    mod, _, name = path.partition(".")
    try:
        op = getattr(getattr(bpy.ops, mod), name)
        rna = op.get_rna_type()
    except Exception:
        allops = [f"{m}.{o}" for m in dir(bpy.ops) for o in dir(getattr(bpy.ops, m))]
        c = difflib.get_close_matches(path, allops, 6, 0.5)
        return f"no operator bpy.ops.{path}" + (f". did you mean: {', '.join(c)}" if c else "")
    lines = [f"bpy.ops.{path}(): {rna.description}"]
    for p in rna.properties:
        if p.identifier == "rna_type":
            continue
        lines.append(f" {p.identifier}: {_prop_sig(p)}")
    return "\n".join(lines)


_NODE_DOC_CACHE = {}


def node_doc(idname):
    """Cached: probing creates temporary datablocks, which makes the GUI redraw."""
    if idname not in _NODE_DOC_CACHE:
        _NODE_DOC_CACHE[idname] = _node_doc(idname)
    return _NODE_DOC_CACHE[idname]


def _node_doc(idname):
    t = getattr(bpy.types, idname)
    node, tree = probe_node(idname)
    lines = [f"{idname} '{t.bl_rna.name}'" + (f" (tree: {tree.bl_idname})" if tree else "")]
    if node is None:
        return lines[0] + "\n(could not instantiate)"
    try:
        base = set(p.identifier for p in bpy.types.Node.bl_rna.properties)
        for parent in (bpy.types.ShaderNode, bpy.types.GeometryNode, bpy.types.CompositorNode, bpy.types.FunctionNode):
            if isinstance(node, parent):
                base |= set(p.identifier for p in parent.bl_rna.properties)
        props = [p for p in node.bl_rna.properties if p.identifier not in base]
        if props:
            lines.append("props: " + "; ".join(f"{p.identifier}={_prop_sig(p, short=False)}" for p in props))
        lines.append("in: " + _sockets(node.inputs))
        lines.append("out: " + _sockets(node.outputs, outputs=True))
    finally:
        tree.nodes.remove(node)
    return "\n".join(lines)


def _sockets(socks, outputs=False):
    parts = []
    names = [s.name for s in socks]
    for i, s in enumerate(socks):
        if not getattr(s, "enabled", True):
            continue
        typ = s.type.lower() if hasattr(s, "type") else s.bl_idname
        nm = s.name if names.count(s.name) == 1 else f"{s.name}#{s.identifier}"
        p = f"{nm}:{typ}"
        if not outputs and hasattr(s, "default_value"):
            try:
                v = s.default_value
                p += "=" + (vec(v) if hasattr(v, "__len__") and not isinstance(v, str) else (num(v) if isinstance(v, (int, float)) else repr(v)))
            except Exception:
                pass
        parts.append(p)
    return ", ".join(parts) if parts else "-"


_MOD_TYPES = None


def modifier_struct(name):
    global _MOD_TYPES
    if _MOD_TYPES is None:
        _MOD_TYPES = {}
        for idn in dir(bpy.types):
            t = getattr(bpy.types, idn)
            try:
                if isinstance(t, type) and issubclass(t, bpy.types.Modifier) and t is not bpy.types.Modifier:
                    _MOD_TYPES[idn] = t
            except Exception:
                pass
    enum = [e.identifier for e in bpy.types.Modifier.bl_rna.properties["type"].enum_items]
    up = name.upper()
    if up in enum:
        camel = "".join(w.capitalize() for w in up.split("_"))
        for idn, t in _MOD_TYPES.items():
            if idn.lower() == (camel + "Modifier").lower():
                return t
        special = {"SUBSURF": "SubsurfModifier", "NODES": "NodesModifier", "SMOOTH_CORRECTIVE": "CorrectiveSmoothModifier",
                   "SMOOTH_LAPLACIAN": "LaplacianSmoothModifier", "UV_PROJECT": "UVProjectModifier", "UV_WARP": "UVWarpModifier",
                   "MESH_DEFORM": "MeshDeformModifier", "PARTICLE_SYSTEM": "ParticleSystemModifier"}
        if up in special and hasattr(bpy.types, special[up]):
            return getattr(bpy.types, special[up])
    return None


def search(word, limit=30):
    w = word.lower()
    hits = []
    for idn in dir(bpy.types):
        if w in idn.lower() and not idn.isupper() and "_PT_" not in idn and "_MT_" not in idn and "_OT_" not in idn and "_UL_" not in idn and "_HT_" not in idn:
            hits.append(("type", idn))
    for m in dir(bpy.ops):
        for o in dir(getattr(bpy.ops, m)):
            if w in o.lower() or w == m:
                hits.append(("op", f"{m}.{o}"))
    core = ("Object", "Mesh", "Scene", "RenderSettings", "Material", "World", "Light", "Camera", "SceneEEVEE", "CyclesRenderSettings",
            "ViewLayer", "Image", "Curve", "ToolSettings", "Collection", "BlendData", "SpaceView3D", "View3DShading", "ImageFormatSettings")
    for c in core:
        t = getattr(bpy.types, c, None)
        if t is None:
            continue
        for p in t.bl_rna.properties:
            if w in p.identifier.lower():
                hits.append(("prop", f"{c}.{p.identifier}"))
    if not hits:
        return f"nothing matches '{word}'"
    by = {}
    for k, v in hits:
        by.setdefault(k, []).append(v)
    out = []
    for k in ("prop", "type", "op"):
        if k in by:
            vals = by[k]
            vals.sort(key=lambda x: (len(x), x))
            out.append(f"{k}s: " + ", ".join(vals[:limit]) + (f" (+{len(vals) - limit})" if len(vals) > limit else ""))
    return "\n".join(out)


def lookup(q):
    q = q.strip()
    if not q:
        return __doc__
    if q.startswith("?"):
        return search(q[1:].strip())
    if q.startswith("bpy.ops."):
        return op_doc(q[8:])
    if q.startswith("bpy.types."):
        q = q[10:]
    low = q.lower()
    if low.startswith(("modifier ", "mod ")):
        t = modifier_struct(q.split(None, 1)[1].strip())
        return struct_doc(t) if t else "unknown modifier type. types: " + ", ".join(e.identifier for e in bpy.types.Modifier.bl_rna.properties["type"].enum_items)
    if low.startswith("node "):
        idn = resolve_node_type(q.split(None, 1)[1].strip())
        return node_doc(idn) if idn else "unknown node"
    flt = None
    if " " in q:
        q, flt = q.split(None, 1)
        flt = flt.strip()
    head, _, rest = q.partition(".")
    t = getattr(bpy.types, head, None)
    if t is not None and getattr(t, "bl_rna", None) is not None:
        if issubclass(t, bpy.types.Node) and not rest and not flt:
            return node_doc(head)
        if rest:
            if "*" in rest or "?" in rest:
                return struct_doc(t, flt=rest)
            return prop_doc(t, rest)
        return struct_doc(t, flt=flt)
    # operator without bpy.ops prefix
    if rest and hasattr(bpy.ops, head) and not head[0].isupper():
        return op_doc(q)
    idn = resolve_node_type(q)
    if idn:
        return node_doc(idn)
    mt = modifier_struct(q)
    if mt:
        return struct_doc(mt, flt=flt)
    cands = [n for n in dir(bpy.types) if not n.isupper() and "_" not in n]
    c = difflib.get_close_matches(head, cands, 6, 0.6)
    return f"unknown '{q}'." + (f" did you mean: {', '.join(c)}." if c else "") + " Try '?word' to search."
