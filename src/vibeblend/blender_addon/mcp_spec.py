"""MCP tool definitions + JSON-RPC handling shared by the in-Blender HTTP endpoint and the stdio bridge.

Pure Python (no bpy import) so the stdio bridge can load this file outside Blender.
`call(cmd, args) -> response dict` is injected by the host.
"""
VERSION = "2.0.0"
SUPPORTED = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

INSTRUCTIONS = """Blender control via VibeBlend (token-lean).
Workflow: `scene` (compact overview) -> `python` (persistent namespace, last expression is returned, result includes a scene diff so re-querying is rarely needed) -> `view` only for visual checks (~200 image tokens). Use `api` for the exact live API of the running Blender instead of guessing; `inspect` for object/material/node details (node trees come as editable DSL).
python namespace: bpy, D=bpy.data, C=bpy.context, bmesh, Vector, Matrix, Euler, math, vb (helpers: vb.help(), vb.help('dsl')). Prefer vb/data API over bpy.ops (no context errors, works headless).
vb: mesh(kind,name,loc,rot=deg,size|radius,dims,mat,smooth) mat(name,color='#hex',metal,rough,emit,alpha) light(kind,energy,loc,target) camera(loc,target,lens) studio(obj) mod(o,'BEVEL',width=.02) shade(o,angle) animate(o,'location',{1:(0,0,0),60:(0,0,2)}) shader(mat,dsl) gn(o,dsl) gn_set(o,Count=5) render(path) clear() ground(o) bbox(o) dup scatter delete.
Blender 5.x API: engine 'BLENDER_EEVEE' (not _NEXT); Action.fcurves removed -> vb.fcurves(o)/channelbag; GN modifier inputs md.properties.inputs.Socket_N.value (5.2+, md['Socket_N'] fails); scene.node_tree removed -> scene.compositing_node_group (5.3: compositor_effects); VSE .sequences -> .strips; Principled: 'Specular IOR Level','Transmission Weight','Coat Weight','Emission Color'; menu sockets take UI names ('Connected'); auto smooth -> vb.shade(o,angle); use_nodes deprecated.
Composition check without image tokens: view mode='text' (in frame / cut / fill / margins); new or moved objects and new or edited materials are checked after every python call (a 'check:' line appears only on problems); inspect 'check' covers the whole scene (floating/intersecting objects, magenta/black/flat materials, light level). Errors list partial changes; undo works headless. Free CC0 assets: vb.ph_search/ph_texture/ph_hdri/ph_model (Poly Haven)."""

TOOLS = [
    {
        "name": "python",
        "description": "Run Python in Blender. Returns stdout, last expression value, compact scene diff, errors with live-API hints. Outdated API is auto-fixed.",
        "inputSchema": {"type": "object", "properties": {
            "code": {"type": "string"},
            "diff": {"type": "boolean", "description": "report scene changes (default true)"}},
            "required": ["code"]},
    },
    {
        "name": "scene",
        "description": "Compact scene overview: objects by collection with type, transform, dims, mesh stats, materials, modifiers.",
        "inputSchema": {"type": "object", "properties": {
            "filter": {"type": "string", "description": "comma list: name globs, TYPES (MESH,LIGHT..), #Collection"},
            "detail": {"type": "integer", "description": "0 names | 1 default | 2 more"}}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "inspect",
        "description": "Details of an object, material/node group/world (node graph as editable DSL), 'render'|'eevee'|'cycles'|'scene'|'compositor', a datablock, any Python expression, or 'check' (scene doctor: floating/intersecting objects, scale, light, camera).",
        "inputSchema": {"type": "object", "properties": {
            "target": {"type": "string"},
            "depth": {"type": "integer", "description": "2 = include node trees of the object"}},
            "required": ["target"]},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "api",
        "description": "Live API of this Blender version: 'Object', 'Object.location', 'Light ?shadow', 'bpy.ops.mesh.bevel', node 'Principled'/'GeometryNodeSetPosition' (sockets), 'modifier BEVEL', '?word' search.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "view",
        "description": "Small image of the scene (+ exposure stats; camera views add a frame analysis). mode='text' returns only the camera frame analysis (in/cut/out/hidden objects, fill, margins; no image, ~60 tokens) - check composition with it first. view: auto|viewport|camera|persp|front|right|top|quad|sheet|frames[:N]|ui. shading: solid|material|id|render (id = colour per part + legend with positions; vb.pick(x,y) names what is at a point). target: frame these objects (names, globs, 'selected'). mode='qa': target = a vb.qa finding id (marked crop, ~90 tokens) or '#Asset' (check sheet, ~480 tokens).",
        "inputSchema": {"type": "object", "properties": {
            "view": {"type": "string"},
            "size": {"type": "integer", "description": "long side px, default 512"},
            "shading": {"type": "string"},
            "target": {"type": "string"},
            "mode": {"type": "string", "enum": ["image", "text", "qa"]}}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "checkpoint",
        "description": "Scene checkpoints: save|restore|list|delete (name, default 'auto'); undo|redo (steps) works "
                       "in GUI and headless (auto snapshot before each python call).",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["save", "restore", "list", "delete", "undo", "redo"]},
            "name": {"type": "string"}, "steps": {"type": "integer"}}, "required": ["action"]},
    },
]


def tool_request(name, a):
    """MCP tool call -> (command, args) for the add-on dispatcher."""
    a = a or {}
    if name == "python":
        return "exec", {"code": a.get("code", ""), "diff": a.get("diff", True)}
    if name == "scene":
        return "scene", {"filter": a.get("filter", ""), "detail": a.get("detail", 1)}
    if name == "inspect":
        return "inspect", {"target": a.get("target", ""), "depth": a.get("depth", 1)}
    if name == "api":
        return "api", {"query": a.get("query", "")}
    if name == "view":
        return "view", {"view": a.get("view", "auto"), "size": a.get("size", 512), "shading": a.get("shading", "solid"),
                        "target": a.get("target"), "mode": a.get("mode", "image")}
    if name == "checkpoint":
        act = a.get("action", "list")
        if act in ("undo", "redo"):
            return act, {"steps": a.get("steps", 1)}
        return "checkpoint", {"action": act, "name": a.get("name") or "auto"}
    raise KeyError(f"unknown tool {name}")


RESOURCES = [{"uri": "blender://scene", "name": "scene", "description": "compact scene overview",
              "mimeType": "text/plain"}]
RESOURCE_TEMPLATES = [
    {"uriTemplate": "blender://object/{name}", "name": "object", "description": "details of one object",
     "mimeType": "text/plain"},
    {"uriTemplate": "blender://material/{name}", "name": "material", "description": "details of one material",
     "mimeType": "text/plain"},
    {"uriTemplate": "blender://collection/{name}", "name": "collection", "description": "overview of one collection",
     "mimeType": "text/plain"},
]


def resource_request(uri):
    """blender:// URI -> (command, args), or None if unknown."""
    from urllib.parse import unquote
    if not uri.startswith("blender://"):
        return None
    kind, _, name = uri[len("blender://"):].partition("/")
    name = unquote(name)
    if kind == "scene" and not name:
        return "resource", {"kind": "scene", "name": ""}
    if name and kind in ("object", "material", "collection"):
        return "resource", {"kind": kind, "name": name}
    return None


def to_content(res):
    content = []
    if res.get("image"):
        content.append({"type": "image", "data": res["image"], "mimeType": res.get("mime", "image/jpeg")})
    content.append({"type": "text", "text": res.get("text", "") or "ok"})
    return content, not res.get("ok", True)


def handle_rpc(msg, call, server_name="vibeblend"):
    """One JSON-RPC message -> response dict, or None for notifications."""
    mid = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if mid is None:
        return None
    try:
        if method == "initialize":
            req = params.get("protocolVersion")
            result = {"protocolVersion": req if req in SUPPORTED else SUPPORTED[0],
                      "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
                      "serverInfo": {"name": server_name, "version": VERSION}, "instructions": INSTRUCTIONS}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                cmd, args = tool_request(params.get("name"), params.get("arguments"))
                content, is_err = to_content(call(cmd, args))
            except Exception as e:  # tool error, never kill the session
                content, is_err = [{"type": "text", "text": f"ERR {type(e).__name__}: {e}"}], True
            result = {"content": content, "isError": is_err}
        elif method == "resources/list":
            result = {"resources": RESOURCES}
        elif method == "resources/templates/list":
            result = {"resourceTemplates": RESOURCE_TEMPLATES}
        elif method == "resources/read":
            uri = params.get("uri") or ""
            req = resource_request(uri)
            res = call(req[0], req[1]) if req else None  # a raising call falls through to -32603 below
            if not res or res.get("missing"):  # unknown URI, or the resource command found no such datablock
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32002, "message": f"resource not found: {uri}"}}
            if not res.get("ok", True):  # Blender busy, crash recovery, an add-on without the resource command
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": res.get("text", "") or "failed"}}
            result = {"contents": [{"uri": uri, "mimeType": "text/plain", "text": res.get("text", "") or "ok"}]}
        elif method == "prompts/list":
            result = {"prompts": []}
        elif method == "logging/setLevel":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:  # pragma: no cover
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}
