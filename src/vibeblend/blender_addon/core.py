"""Command dispatcher: one JSON request -> one compact response. Runs on Blender's main thread."""
import difflib
import time
import traceback

import bpy

from . import apidoc, capture, checkpoint, compat, execlog, executor, nodedsl, sceneinfo
from . import guard
from .fmt import short_repr, trunc

VERSION = "2.0.0"
STATS = {"calls": 0, "chars_out": 0, "errors": 0, "last": ""}


def guard_note():
    """' | tier scene' (+ ' allow 2 dirs' for a list of folders) while the permission guard is not at its defaults."""
    st = guard.state()
    n = "" if st["allow"] == "*" else " allow %d dirs" % len(st["allow"])
    return " | tier %s%s" % (st["tier"], n)


def _inspect(target, depth=1, log=True):
    """Answer for an inspect target; the call is logged once (execlog) unless log is False (MCP resource lookups)."""
    t0 = time.perf_counter()
    refused = []
    ok = False
    try:
        text = _inspect_body(target, depth, refused)
        ok = True
    finally:
        note = execlog.write("inspect", target or "", ok, (time.perf_counter() - t0) * 1000, guard.tier(),
                             refused) if log else None
    return text + "\n" + note if note else text


def _inspect_body(target, depth, refused):
    t = (target or "").strip()
    if not t:
        return sceneinfo.scene_summary(detail=2)
    low = t.lower()
    if low.startswith(("pipeline:", "qa:")):
        from .game import asset as _asset, checks as _checks, status as _status
        name = t.partition(":")[2].strip()
        name, _sep, sub = name.partition("/")  # pipeline:Crate/bake, pipeline:Crate/bake/ao/body
        target = name if name.startswith("#") or bpy.data.objects.get(name) else "#" + name
        a = _asset.resolve(target)
        if low.startswith("qa:"):
            return _checks.listing(a)
        return _status.format_detail(a, sub.strip()) if sub.strip() else _status.format(a)
    if low == "check" or low.startswith("check:"):
        from . import doctor
        return doctor.check(t.partition(":")[2].strip() or None)
    if low in ("scene", "render", "eevee", "cycles", "view_layer", "world", "compositor", "comp", "tool", "units"):
        sc = bpy.context.scene
        if low == "scene":
            return sceneinfo.scene_header(sc) + "\n" + " ".join(sceneinfo.rna_nondefault(sc, maxn=60))
        if low == "render":
            return "render: " + " ".join(sceneinfo.rna_nondefault(sc.render, maxn=80)) + "\nimage_settings: " + " ".join(sceneinfo.rna_nondefault(sc.render.image_settings))
        if low == "eevee":
            return "eevee: " + " ".join(sceneinfo.rna_nondefault(sc.eevee, maxn=80))
        if low == "cycles":
            return "cycles: " + " ".join(sceneinfo.rna_nondefault(sc.cycles, maxn=80))
        if low == "view_layer":
            return "view_layer: " + " ".join(sceneinfo.rna_nondefault(bpy.context.view_layer, maxn=80))
        if low == "units":
            return " ".join(sceneinfo.rna_nondefault(sc.unit_settings, include_all=True))
        if low == "tool":
            return " ".join(sceneinfo.rna_nondefault(sc.tool_settings, maxn=60))
        if low == "world":
            if not sc.world:
                return "no world"
            return nodedsl.dump(sc.world) if sc.world.node_tree else str(sc.world)
        if low in ("compositor", "comp"):
            tree = getattr(sc, "compositing_node_group", None) or getattr(sc, "node_tree", None)
            out = nodedsl.dump(tree) if tree else "no compositor tree"
            effects = getattr(sc, "compositor_effects", None)
            if effects is not None and len(effects):
                out += "\neffects: " + ", ".join(f"{e.name}({e.node_group.name if e.node_group else '-'})" for e in effects)
            return out
    pref, _, rest = t.partition(":")
    if rest and pref in ("mat", "material"):
        m = bpy.data.materials.get(rest)
        return nodedsl.dump(m) if m and m.node_tree else f"no material '{rest}'"
    if rest and pref in ("ng", "nodes", "group"):
        g = bpy.data.node_groups.get(rest)
        return nodedsl.dump(g) if g else f"no node group '{rest}'"
    if rest and pref in ("obj", "object"):
        t = rest
    ob = bpy.data.objects.get(t)
    if ob is not None:
        out = sceneinfo.object_detail(ob)
        if depth >= 2:
            for m in ob.modifiers:
                if m.type == "NODES" and m.node_group:
                    out += "\n" + nodedsl.dump(m.node_group)
            for s in ob.material_slots:
                if s.material and s.material.node_tree:
                    out += "\n" + nodedsl.dump(s.material)
        return out
    for coll, kind in ((bpy.data.materials, "mat"), (bpy.data.node_groups, "ng"), (bpy.data.worlds, "world")):
        x = coll.get(t)
        if x is not None:
            if kind == "ng":
                return nodedsl.dump(x)
            return nodedsl.dump(x) if x.node_tree else " ".join(sceneinfo.rna_nondefault(x))
    for attr in ("meshes", "cameras", "lights", "images", "collections", "actions", "curves", "textures", "scenes", "texts"):
        x = getattr(bpy.data, attr).get(t)
        if x is not None:
            extra = ""
            if attr == "collections":
                extra = "\nobjects: " + ",".join(o.name for o in x.objects) + ("\nchildren: " + ",".join(c.name for c in x.children) if x.children else "")
            if attr == "texts":
                return trunc(x.as_string(), 4000)
            return f"{type(x).__name__}'{x.name}': " + " ".join(sceneinfo.rna_nondefault(x, maxn=60)) + extra
    # python expression in the exec namespace
    try:
        with guard.user_code() as rec:
            try:
                v = eval(t, executor.namespace())
            finally:
                refused.extend(rec.refused)
    except Exception as e:
        names = list(bpy.data.objects.keys()) + list(bpy.data.materials.keys()) + list(bpy.data.node_groups.keys())
        c = difflib.get_close_matches(t, names, 6, 0.4)
        return f"not found: '{t}' ({type(e).__name__}: {e})" + (f". close: {', '.join(c)}" if c else "")
    if isinstance(v, bpy.types.NodeTree):
        return nodedsl.dump(v)
    if isinstance(v, (bpy.types.Material, bpy.types.World)) and v.node_tree:
        return nodedsl.dump(v)
    if isinstance(v, bpy.types.Object):
        return sceneinfo.object_detail(v)
    if isinstance(v, bpy.types.bpy_struct):
        return f"{type(v).__name__}: " + " ".join(sceneinfo.rna_nondefault(v, include_all=depth >= 2, maxn=120))
    return short_repr(v)


def handle(cmd, args):
    """Return dict with 'text' (+ optional 'image','mime'). Raise for protocol errors."""
    a = args or {}
    if cmd == "ping":
        gs = "" if guard.is_default() else guard_note()
        return {"text": f"VibeBlend {VERSION} | Blender {bpy.app.version_string} | {'background' if bpy.app.background else 'GUI'} | "
                        f"file: {bpy.data.filepath or '(unsaved)'} | python {__import__('sys').version.split()[0]}{gs}",
                "pid": __import__("os").getpid()}
    if cmd == "exec":
        text, ok = executor.run(a.get("code", ""), want_diff=a.get("diff", True), max_out=int(a.get("max_out", 3000)),
                                use_lint=a.get("lint", True), undo=a.get("undo", True))
        return {"text": text, "ok": ok}
    if cmd == "scene":
        return {"text": sceneinfo.scene_summary(a.get("filter", ""), int(a.get("detail", 1)), int(a.get("limit", 150)))}
    if cmd == "inspect":
        return {"text": trunc(_inspect(a.get("target", ""), int(a.get("depth", 1))), int(a.get("max_out", 6000)))}
    if cmd == "resource":  # MCP resources: exact-name lookup, ok False when the datablock does not exist
        kind, name = a.get("kind", ""), a.get("name", "")
        if kind == "scene":
            return {"text": sceneinfo.scene_summary("", 1, 150)}
        if kind == "object" and bpy.data.objects.get(name) is not None:
            return {"text": trunc(_inspect("obj:" + name, 1, log=False), 6000)}
        if kind == "material" and bpy.data.materials.get(name) is not None:
            m = bpy.data.materials[name]
            txt = nodedsl.dump(m) if m.node_tree else " ".join(sceneinfo.rna_nondefault(m))
            return {"text": trunc(txt or f"material '{name}'", 6000)}
        if kind == "collection" and bpy.data.collections.get(name) is not None:
            return {"text": sceneinfo.scene_summary("#" + name, 1, 150)}
        return {"text": f"no {kind} '{name}'", "ok": False, "missing": True}  # MCP: -32002, other failures -32603
    if cmd == "api":
        try:
            return {"text": trunc(apidoc.lookup(a.get("query", "")), int(a.get("max_out", 6000)))}
        finally:
            apidoc.cleanup()
    if cmd == "view":
        if a.get("view") == "ui":
            return capture.ui_screenshot(size=int(a.get("size", 1024)))
        return capture.view(a.get("view", "auto"), int(a.get("size", 512)), a.get("shading", "solid"), a.get("path"),
                            int(a.get("quality", 80)), target=a.get("target"), mode=a.get("mode", "image"))
    if cmd == "recover":
        msg = guard.require("scene", "recover")
        if msg:
            return {"text": msg, "ok": False}
        return {"text": checkpoint.recover(a.get("path", ""), a.get("label", "the last snapshot"))}
    if cmd == "checkpoint":
        act = a.get("action", "save")
        name = a.get("name") or "auto"
        if act == "save":
            return {"text": checkpoint.save(name)}
        if act == "restore":
            msg = guard.require("scene", "checkpoint restore")
            if msg:
                return {"text": msg, "ok": False}
            return {"text": checkpoint.restore(name)}
        if act == "delete":
            return {"text": checkpoint.delete(name)}
        return {"text": checkpoint.listing()}
    if cmd == "undo" or cmd == "redo":
        msg = guard.require("scene", cmd)       # at tier read an undo/redo would bring changes in
        if msg:
            return {"text": msg, "ok": False}
        if not compat.has_window():
            txt = checkpoint.undo(int(a.get("steps", 1)), redo=cmd == "redo")
            return {"text": txt + "\n" + sceneinfo.scene_header(), "ok": not txt.startswith("nothing")}
        ovr = compat.view3d_override() or {}
        n = int(a.get("steps", 1))
        with bpy.context.temp_override(**ovr):
            for _ in range(n):
                (bpy.ops.ed.undo if cmd == "undo" else bpy.ops.ed.redo)()
        executor.drop_stale_refs()
        return {"text": f"{cmd} x{n}\n" + sceneinfo.scene_header()}
    if cmd == "reset":
        executor.reset_namespace()
        return {"text": "namespace reset"}
    if cmd == "help":
        from . import vb
        return {"text": vb.help(a.get("name"))}
    if cmd == "quit":
        if bpy.app.background:
            raise SystemExit(0)
        return {"text": "quit ignored in GUI mode"}
    raise ValueError(f"unknown command '{cmd}'. commands: ping exec scene inspect api view checkpoint undo redo reset help")


def dispatch(req):
    """Wrap handle(): never raises, always returns a response dict."""
    t0 = time.perf_counter()
    rid = req.get("id")
    cmd = req.get("cmd", "")
    STATS["calls"] += 1
    STATS["last"] = cmd
    try:
        res = handle(cmd, req.get("args") or {})
        res.setdefault("ok", True)
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001
        STATS["errors"] += 1
        tb = traceback.format_exc(limit=4)
        res = {"ok": False, "text": f"ERR {type(e).__name__}: {e}\n{trunc(tb, 1200)}"}
    res["id"] = rid
    res["ms"] = int((time.perf_counter() - t0) * 1000)
    STATS["chars_out"] += len(res.get("text", ""))
    return res
