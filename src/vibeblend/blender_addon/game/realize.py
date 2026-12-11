"""Instances as mesh (spec 8: collection and geometry-nodes instances in the source are realized for bake and export).

A geometry-nodes modifier can output instances (Instance on Points: bolts, rivets, a pattern), and an empty parented
to a part can instance a collection. Evaluated meshes (new_from_object, to_mesh) hold neither, so they would vanish
from the bake mesh, the exported file and the triangle counts. A temporary copy of the part (freeze, highpoly) gets a
Realize Instances modifier (VB_Realize) and, for the collection instances below it, a modifier that joins their
collections (VB_Collections) in place; the bake worker realizes the instances of its own copies (authored highs).
The source in the user's file is never changed. Loaded by file path in the bake worker: no add-on imports."""
import bpy

GROUP = "VB_RealizeInstances"
MODIFIER = "VB_Realize"
VERSION = 1
COLLECTIONS = "VB_Collections"  # modifier and (temporary, per call) node group of the collection instances


def may_instance(o):
    """True when o has a geometry-nodes modifier of its own (VibeBlend's VB_* ones make no instances)."""
    return o is not None and any(m.type == "NODES" and not m.name.startswith("VB_") and m.show_viewport
                                 for m in getattr(o, "modifiers", ()))


def instances(o, dg=None):
    """[(instance object (evaluated), world matrix)] that o's evaluation outputs as instances (o in the scene)."""
    if not may_instance(o):
        return []
    dg = dg or bpy.context.evaluated_depsgraph_get()
    return [(i.object, i.matrix_world.copy()) for i in dg.object_instances
            if i.is_instance and i.parent is not None and i.parent.original == o]


def tris(o, dg=None):
    """Triangles of o's geometry-nodes instances (0 without)."""
    n = 0
    for ob, _mw in instances(o, dg):
        me = getattr(ob, "data", None)
        if ob.type == "MESH" and me is not None:
            n += sum(len(p.vertices) - 2 for p in me.polygons)
    return n


def group():
    ng = bpy.data.node_groups.get(GROUP)
    if ng is not None and ng.get("vb_version") == VERSION:
        return ng
    if ng is not None:
        ng.name = GROUP + "_old"
    ng = bpy.data.node_groups.new(GROUP, "GeometryNodeTree")
    ng["vb_version"] = VERSION
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi, go = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    real = ng.nodes.new("GeometryNodeRealizeInstances")
    ng.links.new(gi.outputs["Geometry"], real.inputs["Geometry"])
    ng.links.new(real.outputs["Geometry"], go.inputs["Geometry"])
    return ng


def add(o):
    """Append VB_Realize to o (a copy VibeBlend owns) when its evaluation outputs instances; True when added."""
    if o.modifiers.get(MODIFIER) is not None or not instances(o):
        return False
    m = o.modifiers.new(MODIFIER, "NODES")
    m.node_group = group()
    return True


def add_all(objs, scene):
    """add() for objects in the scene or not (the bake worker appends objects without linking them): an unlinked
    one is linked for the check and unlinked again. Returns the names that got VB_Realize."""
    out = []
    coll = scene.collection
    for o in objs:
        if not may_instance(o):
            continue
        linked = o.name in coll.objects
        if not linked:
            coll.objects.link(o)
        try:
            if add(o):
                out.append(o.name)
        finally:
            if not linked:
                coll.objects.unlink(o)
    return out


def _owner(o):
    """The nearest mesh ancestor of o (the part a collection instance belongs to), else None."""
    p = o.parent
    while p is not None and p.type != "MESH":
        p = p.parent
    return p


def collection_instances(part):
    """Visible empties below part (no other mesh between) that instance a collection."""
    return [c for c in part.children_recursive
            if c.instance_type == "COLLECTION" and c.instance_collection is not None and c.type == "EMPTY"
            and _owner(c) == part and c.visible_get()]


def collection_tris(part, dg=None):
    """Triangles of the collections instanced below part."""
    cs = collection_instances(part)
    if not cs:
        return 0
    dg = dg or bpy.context.evaluated_depsgraph_get()
    keep = set(cs)
    n = 0
    for i in dg.object_instances:
        if i.is_instance and i.parent is not None and i.parent.original in keep and i.object.type == "MESH":
            n += sum(len(p.vertices) - 2 for p in i.object.data.polygons)
    return n


def add_collections(t, part):
    """Append VB_Collections to t (a copy of part VibeBlend owns, placed at t.matrix_world): the collections
    instanced below part, realized and placed as the viewport shows them relative to t. Returns the node group to
    remove after the evaluation, or None."""
    cs = collection_instances(part)
    if not cs:
        return None
    ng = bpy.data.node_groups.new(COLLECTIONS, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n, links = ng.nodes, ng.links
    gi, go = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    join = n.new("GeometryNodeJoinGeometry")
    inv = t.matrix_world.inverted_safe()
    for c in reversed(cs):  # the join's multi-input lists the last link first
        info = n.new("GeometryNodeCollectionInfo")
        info.transform_space = "ORIGINAL"  # the collection's objects around its instance offset
        info.inputs["Collection"].default_value = c.instance_collection
        real = n.new("GeometryNodeRealizeInstances")
        move = n.new("GeometryNodeTransform")
        if "Mode" in move.inputs:  # components or matrix: a menu input in 5.x, a node property in 4.2
            move.inputs["Mode"].default_value = "Matrix"
        elif hasattr(move, "mode"):
            move.mode = "MATRIX"  # enables the Transform input
        mat = n.new("FunctionNodeCombineMatrix")
        rel = inv @ c.matrix_world  # a full matrix: a non-uniform part scale under a rotated empty is a shear
        for col in range(4):
            for row in range(4):
                mat.inputs[col * 4 + row].default_value = rel[row][col]
        links.new(info.outputs[0], real.inputs[0])
        links.new(real.outputs[0], move.inputs["Geometry"])
        links.new(mat.outputs[0], move.inputs["Transform"])
        links.new(move.outputs[0], join.inputs[0])
    links.new(gi.outputs[0], join.inputs[0])
    links.new(join.outputs[0], go.inputs[0])
    m = t.modifiers.new(COLLECTIONS, "NODES")
    m.node_group = ng
    return ng
