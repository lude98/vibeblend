"""Node graphs as compact, round-trippable text.

The same format is produced by dump() (inspect) and consumed by apply(), so the
model can read a material / geometry-nodes tree, edit a few lines and send them
back. ~5-10x fewer tokens than equivalent bpy code.

Syntax (one statement per line, '#' starts a comment):
  noise = TexNoise; Scale=8; Detail=4          create-or-update node 'noise' (type alias or bl_idname)
  noise; Roughness=0.7                         set values on an existing node
  noise.Fac > bsdf.Roughness                   link (socket by name, identifier, or #index)
  noise > ramp                                 link first output -> first matching input
  -noise                                       remove node        -a.X > b.Y   remove link
  in Count: Int = 10 [1..100]                  group interface input  (node groups / geometry nodes)
  out Geometry: Geometry                       group interface output
Values: 0.5  (1,2,3)  #ff8800 (sRGB hex -> linear)  MULTIPLY (enum)  'text'  True
Keys: node properties (operation=MULTIPLY, data_type=FLOAT) or input sockets ("Base Color"=#fff).
  Key=node.Socket links instead of setting:  pts = MeshCircle; Vertices=in.Count
Pseudo keys: ramp=[(0,'#000'),(1,'#fff')] ramp_interp=EASE  image=/path/or/name.png
Node refs 'in' / 'out' mean Group Input / Group Output (or the material/world output).
Statements are idempotent: re-sending the same text does not duplicate nodes or links.
"""
import ast
import re

import bpy

from . import apidoc
from .fmt import num, vec

SOCKET_TYPES = {
    "geometry": "NodeSocketGeometry", "geo": "NodeSocketGeometry", "float": "NodeSocketFloat", "int": "NodeSocketInt",
    "integer": "NodeSocketInt", "bool": "NodeSocketBool", "boolean": "NodeSocketBool", "vector": "NodeSocketVector",
    "color": "NodeSocketColor", "string": "NodeSocketString", "object": "NodeSocketObject", "material": "NodeSocketMaterial",
    "collection": "NodeSocketCollection", "image": "NodeSocketImage", "texture": "NodeSocketTexture",
    "rotation": "NodeSocketRotation", "matrix": "NodeSocketMatrix", "menu": "NodeSocketMenu", "shader": "NodeSocketShader",
    "bundle": "NodeSocketBundle", "closure": "NodeSocketClosure",
}
_SOCK_SHORT = {v: k.capitalize() for k, v in SOCKET_TYPES.items() if k not in ("geo", "integer", "boolean")}

_NODE_BASE_PROPS = None


def _base_props():
    global _NODE_BASE_PROPS
    if _NODE_BASE_PROPS is None:
        s = set(p.identifier for p in bpy.types.Node.bl_rna.properties)
        for b in ("ShaderNode", "GeometryNode", "CompositorNode", "FunctionNode", "TextureNode"):
            t = getattr(bpy.types, b, None)
            if t is not None:
                s |= set(p.identifier for p in t.bl_rna.properties)
        _NODE_BASE_PROPS = s
    return _NODE_BASE_PROPS


# ---------------------------------------------------------------- colours

def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(c):
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def hex_to_rgba(h):
    h = h.lstrip("#")
    if len(h) in (3, 4):
        h = "".join(ch * 2 for ch in h)
    vals = [int(h[i:i + 2], 16) / 255 for i in range(0, len(h), 2)]
    rgb = [srgb_to_linear(v) for v in vals[:3]]
    a = vals[3] if len(vals) > 3 else 1.0
    return (*rgb, a)


def rgba_to_hex(c):
    s = "#" + "".join(f"{round(linear_to_srgb(x) * 255):02x}" for x in c[:3])
    if len(c) > 3 and abs(c[3] - 1) > 1e-3:
        s += f"{round(max(0, min(1, c[3])) * 255):02x}"
    return s


def _hex_exact(c):
    """True if the colour survives a hex round trip (so dumping as hex loses nothing visible)."""
    try:
        back = hex_to_rgba(rgba_to_hex(c))
        return all(abs(a - b) < 0.004 for a, b in zip(back, c)) and all(0 <= x <= 1 for x in c[:3])
    except Exception:
        return False


# ---------------------------------------------------------------- value parsing

def parse_value(s):
    s = s.strip()
    if not s:
        return ""
    if re.fullmatch(r"#[0-9a-fA-F]{3,8}", s):
        return hex_to_rgba(s)
    low = s.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("none", "null"):
        return None
    try:
        v = ast.literal_eval(s)
    except Exception:
        return s
    return _hexdeep(v)


def _hexdeep(v):
    if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{3,8}", v):
        return hex_to_rgba(v)
    if isinstance(v, (list, tuple)):
        return type(v)(_hexdeep(x) for x in v)
    return v


def _split_top(s, sep):
    """Split on sep outside quotes/brackets."""
    out, depth, cur, q = [], 0, [], None
    for ch in s:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur))
    return out


def _datablock(kind, name):
    coll = {"Image": bpy.data.images, "Object": bpy.data.objects, "Material": bpy.data.materials,
            "Collection": bpy.data.collections, "NodeTree": bpy.data.node_groups, "Texture": bpy.data.textures,
            "Text": bpy.data.texts, "VectorFont": bpy.data.fonts, "Scene": bpy.data.scenes}.get(kind)
    if coll is None:
        return None
    db = coll.get(name)
    if db is None and kind == "Image":
        import os
        path = bpy.path.abspath(name)
        if os.path.exists(path):
            db = bpy.data.images.load(path, check_existing=True)
    if db is None:
        raise ValueError(f"{kind} '{name}' not found")
    return db


# ---------------------------------------------------------------- sockets

def find_socket(node, key, outputs):
    socks = node.outputs if outputs else node.inputs
    if key is None:
        for s in socks:
            if getattr(s, "enabled", True) and not getattr(s, "hide", False) and s.bl_idname != "NodeSocketVirtual":
                return s
        return None
    key = key.strip()
    m = re.fullmatch(r"(.+?)#(\d+)", key)
    if m and m.group(1) != "":
        name, idx = m.group(1), int(m.group(2))
        same = [s for s in socks if s.name == name and getattr(s, "enabled", True)]
        if idx < len(same):
            return same[idx]
    if key.isdigit():
        i = int(key)
        en = [s for s in socks if getattr(s, "enabled", True)]
        if i < len(en):
            return en[i]
    for pred in (lambda s: s.name == key, lambda s: s.identifier == key, lambda s: s.name.lower() == key.lower(),
                 lambda s: s.identifier.lower() == key.lower()):
        cands = [s for s in socks if pred(s)]
        if cands:
            en = [s for s in cands if getattr(s, "enabled", True)]
            return (en or cands)[0]
    return None


def _socket_names(node, outputs):
    socks = node.outputs if outputs else node.inputs
    return [s.name for s in socks if getattr(s, "enabled", True)]


def set_socket_value(sock, v):
    if not hasattr(sock, "default_value"):
        raise ValueError(f"socket '{sock.name}' has no value")
    cur = sock.default_value
    if isinstance(v, str) and sock.type == "MENU":
        try:
            sock.default_value = v
            return
        except TypeError as e:  # menu items use UI names ('Connected'); accept identifiers ('CONNECTED')
            m = re.search(r"not found in \((.*)\)", str(e))
            items = [x.strip().strip("'\"") for x in m.group(1).split(",")] if m else []
            norm = lambda x: x.lower().replace("_", " ").replace("-", " ").strip()  # noqa: E731
            hit = next((i for i in items if norm(i) == norm(v)), None)
            if hit is None:
                raise ValueError(f"menu '{sock.name}': '{v}' not in {items}") from None
            sock.default_value = hit
            return
    if isinstance(v, str) and sock.type in ("OBJECT", "MATERIAL", "COLLECTION", "IMAGE", "TEXTURE"):
        v = _datablock(sock.type.capitalize(), v)
    elif hasattr(cur, "__len__") and not isinstance(cur, str):
        n = len(cur)
        if isinstance(v, (int, float)):
            v = (float(v),) * n if sock.type != "RGBA" else (float(v),) * 3 + (1.0,)
        v = tuple(v)
        if len(v) == 3 and n == 4:
            v = v + (1.0,)
        if len(v) == 4 and n == 3:
            v = v[:3]
    sock.default_value = v


def _set_prop(node, key, v):
    p = node.bl_rna.properties.get(key)
    if p is None:
        return False
    if p.type == "POINTER" and isinstance(v, str):
        v = _datablock(p.fixed_type.identifier if p.fixed_type else "", v)
    elif p.type == "ENUM" and isinstance(v, str):
        v = v.upper() if v.upper() in [e.identifier for e in p.enum_items] else v
    setattr(node, key, v)
    return True


def set_value(node, key, v):
    key = key.strip().strip("'\"")
    if key == "ramp" and hasattr(node, "color_ramp"):
        cr = node.color_ramp
        stops = list(v)
        while len(cr.elements) > len(stops) and len(cr.elements) > 1:
            cr.elements.remove(cr.elements[-1])
        while len(cr.elements) < len(stops):
            cr.elements.new(0.5)
        for el, (pos, col) in zip(cr.elements, stops):
            el.position = float(pos)
            if isinstance(col, str):
                col = hex_to_rgba(col)
            if isinstance(col, (int, float)):
                col = (col, col, col, 1.0)
            el.color = tuple(col) + ((1.0,) if len(col) == 3 else ())
        return
    if key == "ramp_interp" and hasattr(node, "color_ramp"):
        node.color_ramp.interpolation = str(v).upper()
        return
    if key == "image" and node.bl_idname in ("ShaderNodeTexImage", "ShaderNodeTexEnvironment", "GeometryNodeImageTexture") and isinstance(v, str):
        node.image = _datablock("Image", v)
        return
    props = node.bl_rna.properties
    # exact property match first (props are snake_case, sockets Title Case)
    if key in props and key not in ("name", "inputs", "outputs", "type", "rna_type", "bl_idname"):
        _set_prop(node, key, v)
        return
    sock = find_socket(node, key, outputs=False)
    if sock is not None:
        set_socket_value(sock, v)
        return
    low = key.lower().replace(" ", "_")
    if low in props:
        _set_prop(node, low, v)
        return
    import difflib
    cands = _socket_names(node, False) + [p.identifier for p in props if p.identifier not in _base_props()]
    c = difflib.get_close_matches(key, cands, 4, 0.5)
    raise ValueError(f"'{node.name}' has no input/prop '{key}'" + (f"; did you mean {c}" if c else f"; inputs: {_socket_names(node, False)}"))


# ---------------------------------------------------------------- interface

def _tree_kind(tree):
    return tree.bl_idname


def ensure_interface(tree, in_out, name, typ, default=None, rng=None):
    st = SOCKET_TYPES.get(typ.lower(), typ if typ.startswith("NodeSocket") else None)
    if st is None:
        raise ValueError(f"unknown socket type '{typ}'. types: {', '.join(sorted(set(_SOCK_SHORT.values())))}")
    io = "INPUT" if in_out == "in" else "OUTPUT"
    item = None
    for it in tree.interface.items_tree:
        if getattr(it, "item_type", "") == "SOCKET" and it.in_out == io and it.name == name:
            item = it
            break
    if item is not None and item.socket_type != st:
        tree.interface.remove(item)
        item = None
    if item is None:
        item = tree.interface.new_socket(name, in_out=io, socket_type=st)
    if default is not None and hasattr(item, "default_value"):
        dv = default
        if st == "NodeSocketInt" and isinstance(dv, float):
            dv = int(dv)
        if isinstance(dv, str) and st in ("NodeSocketObject", "NodeSocketMaterial", "NodeSocketCollection", "NodeSocketImage"):
            dv = _datablock(st[10:], dv)
        elif hasattr(item.default_value, "__len__") and not isinstance(item.default_value, str):
            n = len(item.default_value)
            if isinstance(dv, (int, float)):
                dv = (dv,) * n
            dv = tuple(dv)
            if len(dv) == 3 and n == 4:
                dv += (1.0,)
        item.default_value = dv
    if rng and hasattr(item, "min_value"):
        cast = int if st in ("NodeSocketInt",) else float
        item.min_value, item.max_value = cast(rng[0]), cast(rng[1])
    return item


def _ensure_group_node(tree, kind):
    idn = "NodeGroupInput" if kind == "in" else "NodeGroupOutput"
    for n in tree.nodes:
        if n.bl_idname == idn:
            return n
    n = tree.nodes.new(idn)
    return n


_OUTPUT_TYPES = ("ShaderNodeOutputMaterial", "ShaderNodeOutputWorld", "ShaderNodeOutputLight", "NodeGroupOutput",
                 "CompositorNodeComposite", "CompositorNodeViewer")


def resolve_node(tree, ref, create_group=True):
    n = tree.nodes.get(ref)
    if n is not None:
        return n
    low = ref.lower()
    if low in ("in", "input", "group input"):
        if any(n.bl_idname == "NodeGroupInput" for n in tree.nodes) or (create_group and _is_group(tree)):
            return _ensure_group_node(tree, "in")
    if low in ("out", "output", "group output"):
        for t in _OUTPUT_TYPES:
            for n in tree.nodes:
                if n.bl_idname == t and (t != "ShaderNodeOutputMaterial" or n.is_active_output):
                    return n
        if create_group and _is_group(tree):
            return _ensure_group_node(tree, "out")
    # case-insensitive / label match
    for n in tree.nodes:
        if n.name.lower() == low or (n.label and n.label.lower() == low):
            return n
    # type alias of a unique existing node: 'bsdf'/'principled' -> 'Principled BSDF', 'ramp' -> 'Color Ramp'
    try:
        idn = apidoc.resolve_node_type(ref, tree.bl_idname)
    except Exception:
        idn = None
    if idn:
        hits = [n for n in tree.nodes if n.bl_idname == idn]
        if len(hits) == 1:
            return hits[0]
    return None


def _is_group(tree):
    """Node groups (incl. geometry nodes) have Group Input/Output; embedded material/world trees do not."""
    return tree.bl_idname == "GeometryNodeTree" or any(g == tree for g in bpy.data.node_groups)


def _split_ref(tree, ref):
    """'Node Name.Socket' -> (node, socket_key|None)."""
    ref = ref.strip()
    n = resolve_node(tree, ref)
    if n is not None:
        return n, None
    if "." in ref:
        a, b = ref.rsplit(".", 1)
        n = resolve_node(tree, a.strip())
        if n is not None:
            return n, b.strip()
        # socket names never contain dots but node names do: try every split
        parts = ref.split(".")
        for i in range(len(parts) - 1, 0, -1):
            n = resolve_node(tree, ".".join(parts[:i]).strip())
            if n is not None:
                return n, ".".join(parts[i:]).strip()
    raise ValueError(f"no node '{ref.split('.')[0]}' (nodes: {', '.join(x.name for x in tree.nodes)[:300]})")


def _link_exists(tree, a, b):
    return any(l.from_socket == a and l.to_socket == b for l in tree.links)


def _pick_input(node, out_sock):
    en = [s for s in node.inputs if getattr(s, "enabled", True) and s.bl_idname != "NodeSocketVirtual"]
    for s in en:
        if s.type == out_sock.type and not s.is_linked:
            return s
    for s in en:
        if s.type == out_sock.type:
            return s
    for s in en:
        if not s.is_linked:
            return s
    return en[0] if en else None


# ---------------------------------------------------------------- apply

_RX_NODE = re.compile(r"^(?P<name>[^=;>]+?)\s*=\s*(?P<type>[A-Za-z][\w ]*?)\s*(?:;(?P<rest>.*))?$")
_RX_IFACE = re.compile(r"^(?P<io>in|out)\s+(?P<name>[^:]+):\s*(?P<type>\w+)\s*(?:=\s*(?P<def>[^\[]+?))?\s*(?:\[(?P<min>-?[\d.eE+-]+?)\.\.(?P<max>-?[\d.eE+-]+)\])?\s*$")


def apply(tree, text, clear=False, layout=True):
    """Apply DSL text to a node tree. Returns a short summary; raises ValueError listing bad lines."""
    if clear:
        for n in list(tree.nodes):
            tree.nodes.remove(n)
        if hasattr(tree, "interface") and tree.bl_idname == "GeometryNodeTree":
            pass  # keep interface; redefine with in/out lines
    before = set(n.name for n in tree.nodes)
    nlinks0 = len(tree.links)
    errors = []
    created = []
    kind = _tree_kind(tree)
    lines = text.splitlines()
    for ln, raw in enumerate(lines, 1):
        line = raw.split(" #", 1)[0].strip() if not raw.strip().startswith("#") else ""
        if not line:
            continue
        try:
            m = _RX_IFACE.match(line)
            if m and ">" not in line:
                d = parse_value(m.group("def")) if m.group("def") else None
                rng = (float(m.group("min")), float(m.group("max"))) if m.group("min") else None
                ensure_interface(tree, m.group("io"), m.group("name").strip(), m.group("type"), d, rng)
                continue
            if line.startswith("-"):
                body = line[1:].strip()
                if ">" in body:
                    a, b = [x.strip() for x in body.split(">", 1)]
                    na, ka = _split_ref(tree, a)
                    nb, kb = _split_ref(tree, b)
                    sa = find_socket(na, ka, True)
                    sb = find_socket(nb, kb, False)
                    for l in list(tree.links):
                        if l.from_socket == sa and l.to_socket == sb:
                            tree.links.remove(l)
                else:
                    n = resolve_node(tree, body, create_group=False)
                    if n is None:
                        raise ValueError(f"no node '{body}'")
                    tree.nodes.remove(n)
                continue
            if ">" in line and not _RX_NODE.match(line):
                parts = [x.strip() for x in _split_top(line, ">")]
                for a, b in zip(parts, parts[1:]):
                    na, ka = _split_ref(tree, a)
                    nb, kb = _split_ref(tree, b)
                    sa = find_socket(na, ka, True)
                    if sa is None:
                        raise ValueError(f"'{na.name}' has no output '{ka}'; outputs: {_socket_names(na, True)}")
                    sb = find_socket(nb, kb, False) if kb is not None else _pick_input(nb, sa)
                    if sb is None:
                        raise ValueError(f"'{nb.name}' has no input '{kb}'; inputs: {_socket_names(nb, False)}")
                    if not _link_exists(tree, sa, sb):
                        tree.links.new(sa, sb)
                continue
            m = _RX_NODE.match(line)
            if m:
                name, typ, rest = m.group("name").strip(), m.group("type").strip(), m.group("rest")
                idn = apidoc.resolve_node_type(typ, kind)
                if idn is None:
                    import difflib
                    cands = [x for x in apidoc.node_idnames()]
                    short = {c.replace("ShaderNode", "").replace("GeometryNode", "").replace("FunctionNode", "").replace("CompositorNode", ""): c for c in cands}
                    c = difflib.get_close_matches(typ, list(short), 4, 0.6)
                    raise ValueError(f"unknown node type '{typ}'" + (f"; did you mean {c}" if c else "; use api('?word')"))
                n = tree.nodes.get(name)
                if n is not None and n.bl_idname != idn:
                    tree.nodes.remove(n)
                    n = None
                if n is None:
                    n = tree.nodes.new(idn)
                    n.name = name
                    created.append(n)
                if rest:
                    _apply_kv(n, rest)
                continue
            if ";" in line:
                name, rest = line.split(";", 1)
                n = resolve_node(tree, name.strip())
                if n is None:
                    raise ValueError(f"no node '{name.strip()}' (create with: name = Type; ...)")
                _apply_kv(n, rest)
                continue
            raise ValueError("cannot parse (expected 'name = Type; k=v', 'a.Out > b.In', 'name; k=v', 'in Name: Type')")
        except Exception as e:  # collect, keep going
            errors.append(f"L{ln} `{line[:80]}`: {e}")
    if layout:
        auto_layout(tree, only=None if (clear or len(before) <= 2) else set(n.name for n in created))
    summary = f"{tree.name}: nodes {len(tree.nodes)} (+{len([n for n in tree.nodes if n.name not in before])}) links {len(tree.links)} ({len(tree.links) - nlinks0:+d})"
    if errors:
        raise ValueError(summary + "\n" + "\n".join(errors))
    return summary


_RX_REF = re.compile(r"^([A-Za-z_][\w ]*?)\.([A-Za-z_#][\w #]*)$")


def _apply_kv(node, rest):
    # set enum/props first: they change which sockets exist
    pairs, links = [], []
    tree = node.id_data
    for kv in _split_top(rest, ";"):
        kv = kv.strip()
        if not kv:
            continue
        if "=" not in kv:
            raise ValueError(f"expected key=value, got '{kv}'")
        k, v = kv.split("=", 1)
        k, v = k.strip(), v.strip()
        m = _RX_REF.match(v) if k not in ("image", "ramp", "ramp_interp") else None
        src = resolve_node(tree, m.group(1).strip()) if m else None
        if src is not None and src != node:  # Key=node.Socket -> link into input Key
            links.append((k.strip("\"'"), src, m.group(2).strip()))
            continue
        pairs.append((k, parse_value(v)))
    props = node.bl_rna.properties
    pairs.sort(key=lambda kv: 0 if kv[0] in props else 1)
    for k, v in pairs:
        set_value(node, k, v)
    for k, src, sk in links:
        sa = find_socket(src, sk, True)
        if sa is None:
            raise ValueError(f"'{src.name}' has no output '{sk}'; outputs: {_socket_names(src, True)}")
        sb = find_socket(node, k, False)
        if sb is None:
            raise ValueError(f"'{node.name}' has no input '{k}'; inputs: {_socket_names(node, False)}")
        if not _link_exists(tree, sa, sb):
            tree.links.new(sa, sb)


# ---------------------------------------------------------------- layout

def auto_layout(tree, only=None, dx=260, dy=200):
    nodes = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    if not nodes:
        return
    depth = {n.name: 0 for n in nodes}
    # longest path from sources (iterate; graphs are DAGs)
    for _ in range(len(nodes)):
        changed = False
        for l in tree.links:
            a, b = l.from_node.name, l.to_node.name
            if a in depth and b in depth and depth[b] < depth[a] + 1:
                depth[b] = depth[a] + 1
                changed = True
        if not changed:
            break
    cols = {}
    for n in nodes:
        cols.setdefault(depth[n.name], []).append(n)
    if only is None:
        for d, ns in cols.items():
            h = (len(ns) - 1) * dy
            for i, n in enumerate(ns):
                n.location = (d * dx, h / 2 - i * dy)
    else:
        for n in nodes:
            if n.name not in only:
                continue
            nb = [l.to_node for l in tree.links if l.from_node == n] or [l.from_node for l in tree.links if l.to_node == n]
            if nb:
                ref = nb[0]
                sign = -1 if any(l.to_node == ref for l in tree.links if l.from_node == n) else 1
                x = ref.location.x + sign * dx
                y = ref.location.y
                while any(abs(o.location.x - x) < 50 and abs(o.location.y - y) < 120 for o in tree.nodes if o != n):
                    y -= dy
                n.location = (x, y)


# ---------------------------------------------------------------- dump

_default_cache = {}


def _defaults(idname, kind):
    key = (idname, kind)
    if key in _default_cache:
        return _default_cache[key]
    node, tree = apidoc.probe_node(idname, kind)
    d = {"in": {}, "props": {}}
    if node is not None:
        try:
            for s in node.inputs:
                if hasattr(s, "default_value"):
                    d["in"][s.identifier] = _plain(s.default_value)
            for p in node.bl_rna.properties:
                if p.identifier not in _base_props() and p.type not in ("POINTER", "COLLECTION"):
                    try:
                        d["props"][p.identifier] = _plain(getattr(node, p.identifier))
                    except Exception:
                        pass
        finally:
            tree.nodes.remove(node)
    _default_cache[key] = d
    return d


def _plain(v):
    if hasattr(v, "__len__") and not isinstance(v, str):
        try:
            return tuple(round(float(x), 5) for x in v)
        except Exception:
            return str(v)
    if isinstance(v, float):
        return round(v, 5)
    if isinstance(v, set):
        return tuple(sorted(v))
    if isinstance(v, bpy.types.ID):
        return v.name
    return v


def _fmt_val(v, sock_type=None):
    if isinstance(v, bpy.types.ID):
        return repr(v.name)
    if isinstance(v, str):
        return v if re.fullmatch(r"[A-Z0-9_]+", v) else repr(v)
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, (int, float)):
        return num(v)
    if isinstance(v, set):
        return repr(tuple(sorted(v)))
    if hasattr(v, "__len__"):
        t = tuple(v)
        if sock_type == "RGBA" and len(t) in (3, 4) and _hex_exact(t):
            return rgba_to_hex(t)
        return vec(t)
    return repr(v)


def _alias(idname, kind):
    for p in ("ShaderNode", "GeometryNode", "FunctionNode", "CompositorNode", "TextureNode", "Node"):
        if idname.startswith(p):
            short = idname[len(p):]
            if short and apidoc.resolve_node_type(short, kind) == idname:
                return short
            break
    return idname


def _sock_key(sock, socks):
    en = [s for s in socks if getattr(s, "enabled", True)]
    same = [s for s in en if s.name == sock.name]
    if len(same) <= 1:
        return sock.name
    return sock.identifier


def _order(tree):
    nodes = list(tree.nodes)
    indeg = {n.name: 0 for n in nodes}
    for l in tree.links:
        if l.to_node.name in indeg:
            indeg[l.to_node.name] += 1
    out, ready = [], [n for n in nodes if indeg[n.name] == 0]
    seen = set()
    while ready:
        n = ready.pop(0)
        if n.name in seen:
            continue
        seen.add(n.name)
        out.append(n)
        for l in tree.links:
            if l.from_node == n and l.to_node.name in indeg:
                indeg[l.to_node.name] -= 1
                if indeg[l.to_node.name] <= 0:
                    ready.append(l.to_node)
    out += [n for n in nodes if n.name not in seen]
    return out


def dump(tree, header=True, title=None):
    """Node tree -> DSL text (accepts Material/World/Object too)."""
    if not isinstance(tree, bpy.types.NodeTree):
        owner = tree
        tree = tree.node_tree if hasattr(tree, "node_tree") else None
        if tree is None:
            raise ValueError(f"{owner!r} has no node tree")
        title = title or f"{type(owner).__name__} '{owner.name}'"
    kind = _tree_kind(tree)
    L = []
    if header:
        L.append(f"# {kind} {title or repr(tree.name)} nodes:{len(tree.nodes)} links:{len(tree.links)}")
    if hasattr(tree, "interface") and (kind == "GeometryNodeTree" or tree in bpy.data.node_groups.values()):
        for it in tree.interface.items_tree:
            if getattr(it, "item_type", "") != "SOCKET":
                continue
            s = f"{'in' if it.in_out == 'INPUT' else 'out'} {it.name}: {_SOCK_SHORT.get(it.socket_type, it.socket_type)}"
            if it.in_out == "INPUT" and hasattr(it, "default_value"):
                try:
                    s += f" = {_fmt_val(it.default_value, 'RGBA' if it.socket_type == 'NodeSocketColor' else None)}"
                except Exception:
                    pass
                if hasattr(it, "min_value") and (it.min_value > -1e9 or it.max_value < 1e9):
                    s += f" [{num(it.min_value)}..{num(it.max_value)}]"
            L.append(s)
    for n in _order(tree):
        if n.bl_idname == "NodeFrame":
            continue
        d = _defaults(n.bl_idname, kind)
        kv = []
        for p in n.bl_rna.properties:
            pid = p.identifier
            if pid in _base_props() or p.type == "COLLECTION":
                continue
            try:
                v = getattr(n, pid)
            except Exception:
                continue
            if p.type == "POINTER":
                if isinstance(v, bpy.types.ID):
                    kv.append(f"{pid}={repr(v.name)}")
                continue
            if _plain(v) != d["props"].get(pid, object()):
                kv.append(f"{pid}={_fmt_val(v)}")
        if hasattr(n, "color_ramp") and n.color_ramp:
            els = n.color_ramp.elements
            default_ramp = len(els) == 2 and tuple(els[0].color) == (0, 0, 0, 1) and tuple(els[1].color) == (1, 1, 1, 1) and els[0].position == 0 and els[1].position == 1
            if not default_ramp:
                kv.append("ramp=[" + ",".join(f"({num(e.position)},'{rgba_to_hex(e.color)}')" for e in els) + "]")
            if n.color_ramp.interpolation != "LINEAR":
                kv.append(f"ramp_interp={n.color_ramp.interpolation}")
        for s in n.inputs:
            if s.is_linked or not getattr(s, "enabled", True) or not hasattr(s, "default_value") or getattr(s, "hide_value", False):
                continue
            try:
                v = s.default_value
            except Exception:
                continue
            if _plain(v) == d["in"].get(s.identifier, object()):
                continue
            k = _sock_key(s, n.inputs)
            kv.append(f"{k}={_fmt_val(v, s.type)}")
        if n.mute:
            kv.append("mute=True")
        L.append(f"{n.name} = {_alias(n.bl_idname, kind)}" + ("; " + "; ".join(kv) if kv else ""))
    for l in tree.links:
        if not l.is_valid or l.is_muted:
            pass
        L.append(f"{l.from_node.name}.{_sock_key(l.from_socket, l.from_node.outputs)} > {l.to_node.name}.{_sock_key(l.to_socket, l.to_node.inputs)}")
    return "\n".join(L)
