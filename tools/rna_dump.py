"""Dump the complete RNA / operator / node-socket surface of the running bpy to JSON.

Run with the Python that has `bpy` importable (pip bpy) or `blender -b --python`.
Usage: python rna_dump.py out.json
Used to generate the version-diff knowledge base (what changed between Blender versions).
"""
import json
import sys

import bpy


def prop_info(p):
    d = {"t": p.type}
    if p.type == "ENUM":
        try:
            d["items"] = [e.identifier for e in p.enum_items]
        except Exception:
            pass
        if p.is_enum_flag:
            d["flag"] = 1
    if p.type in ("POINTER", "COLLECTION"):
        ft = getattr(p, "fixed_type", None)
        if ft is not None:
            d["ft"] = ft.identifier
    if getattr(p, "is_readonly", False):
        d["ro"] = 1
    al = getattr(p, "array_length", 0)
    if al:
        d["n"] = al
    return d


def struct_info(s):
    rna = s.bl_rna
    props = {}
    for p in rna.properties:
        if p.identifier == "rna_type":
            continue
        props[p.identifier] = prop_info(p)
    funcs = {}
    for f in rna.functions:
        funcs[f.identifier] = [p.identifier for p in f.parameters]
    base = rna.base.identifier if rna.base else None
    return {"base": base, "props": props, "funcs": funcs}


def dump_types():
    out = {}
    for name in dir(bpy.types):
        t = getattr(bpy.types, name)
        rna = getattr(t, "bl_rna", None)
        if rna is None:
            continue
        try:
            out[name] = struct_info(t)
        except Exception as e:  # pragma: no cover
            out[name] = {"err": str(e)}
    return out


def dump_ops():
    out = {}
    for mod in dir(bpy.ops):
        m = getattr(bpy.ops, mod)
        for opn in dir(m):
            try:
                rna = getattr(m, opn).get_rna_type()
            except Exception:
                continue
            out[f"{mod}.{opn}"] = {
                p.identifier: prop_info(p) for p in rna.properties if p.identifier != "rna_type"
            }
    return out


def dump_nodes():
    trees = {
        "ShaderNodeTree": bpy.data.node_groups.new("_s", "ShaderNodeTree"),
        "GeometryNodeTree": bpy.data.node_groups.new("_g", "GeometryNodeTree"),
        "CompositorNodeTree": bpy.data.node_groups.new("_c", "CompositorNodeTree"),
        "TextureNodeTree": bpy.data.node_groups.new("_t", "TextureNodeTree"),
    }
    out = {}
    node_classes = [
        n for n in dir(bpy.types)
        if any(n.startswith(p) for p in ("ShaderNode", "GeometryNode", "CompositorNode", "FunctionNode", "TextureNode", "Node"))
    ]
    for cls in node_classes:
        t = getattr(bpy.types, cls)
        if not hasattr(t, "bl_rna") or not issubclass(t, bpy.types.Node):
            continue
        for tname, tree in trees.items():
            try:
                n = tree.nodes.new(cls)
            except Exception:
                continue
            out.setdefault(cls, {})[tname] = {
                "in": [(s.name, s.identifier, s.bl_idname) for s in n.inputs],
                "out": [(s.name, s.identifier, s.bl_idname) for s in n.outputs],
            }
            tree.nodes.remove(n)
    return out


def main():
    data = {
        "version": bpy.app.version_string,
        "types": dump_types(),
        "ops": dump_ops(),
        "nodes": dump_nodes(),
    }
    with open(sys.argv[-1], "w") as f:
        json.dump(data, f, separators=(",", ":"), sort_keys=True)
    print("ok", data["version"], len(data["types"]), len(data["ops"]), len(data["nodes"]))


if __name__ == "__main__":
    main()
