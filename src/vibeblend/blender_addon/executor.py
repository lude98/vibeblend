"""Run Python inside Blender with a persistent namespace and token-lean results.

- last expression is returned (REPL style) -> no print() needed
- stdout/stderr captured and truncated head+tail
- tracebacks trimmed to the user's code + "did you mean" suggestions computed from
  the live RNA (attribute names, collection keys, operator params, enum items)
- outdated API auto-fixed / hinted via lint.py
- scene diff appended so the model rarely needs to re-query the scene
"""
import ast
import contextlib
import difflib
import io
import os
import re
import sys
import time
import traceback

import bpy

from . import compat, execlog, guard, lint, sceneinfo
from .fmt import short_repr, trunc

FILENAME = "<vb>"
_NS = None


def namespace():
    global _NS
    if _NS is None:
        reset_namespace()
    return _NS


def reset_namespace():
    global _NS
    import bmesh
    import math
    import random

    import mathutils

    from . import vb as vbmod
    _NS = {
        "__name__": "__vb__", "__builtins__": __builtins__,
        "bpy": bpy, "D": bpy.data, "C": bpy.context, "bmesh": bmesh, "mathutils": mathutils,
        "Vector": mathutils.Vector, "Matrix": mathutils.Matrix, "Euler": mathutils.Euler,
        "Quaternion": mathutils.Quaternion, "Color": mathutils.Color,
        "math": math, "pi": math.pi, "radians": math.radians, "degrees": math.degrees,
        "random": random, "vb": vbmod,
    }
    return _NS


def drop_stale_refs():
    """After undo/file load all bpy struct pointers are invalid -> remove them from the namespace."""
    if _NS is None:
        return
    keep = {"bpy", "D", "C", "bmesh", "mathutils", "Vector", "Matrix", "Euler", "Quaternion", "Color",
            "math", "pi", "radians", "degrees", "random", "vb", "__name__", "__builtins__"}
    for k in list(_NS):
        if k in keep:
            continue
        v = _NS[k]
        if isinstance(v, (bpy.types.bpy_struct, bpy.types.bpy_prop_collection)) or (
            isinstance(v, (list, tuple, dict, set)) and _contains_struct(v)):
            del _NS[k]


def _contains_struct(v, depth=0):
    if depth > 2:
        return False
    items = v.values() if isinstance(v, dict) else v
    try:
        for i, x in enumerate(items):
            if i > 50:
                break
            if isinstance(x, (bpy.types.bpy_struct, bpy.types.bpy_prop_collection)):
                return True
            if isinstance(x, (list, tuple, dict, set)) and _contains_struct(x, depth + 1):
                return True
    except Exception:
        return False
    return False


# ---------------------------------------------------------------- suggestions

_SIMPLE = (ast.Name, ast.Attribute, ast.Subscript, ast.Constant, ast.Load, ast.Index if hasattr(ast, "Index") else ast.Constant,
           ast.UnaryOp, ast.USub)


def _safe_expr(node):
    """True if node is a side-effect free access chain (names, attributes, constant subscripts)."""
    for n in ast.walk(node):
        if not isinstance(n, _SIMPLE + (ast.expr_context,)):
            return False
    return True


def _eval_in_frame(expr_node, frame):
    if frame is None or not _safe_expr(expr_node):
        raise ValueError
    code = compile(ast.Expression(expr_node), "<probe>", "eval")
    return eval(code, frame.f_globals, frame.f_locals)


def _names_of(obj):
    names = set()
    rna = getattr(obj, "bl_rna", None)
    if rna is not None:
        names.update(p.identifier for p in rna.properties)
        names.update(f.identifier for f in rna.functions)
    try:
        names.update(n for n in dir(obj) if not n.startswith("_"))
    except Exception:
        pass
    return names


def _close(word, candidates, n=4):
    cands = [c for c in candidates if isinstance(c, str)]
    low = {}
    for c in cands:
        low.setdefault(c.lower(), c)
    m = [low[x] for x in difflib.get_close_matches(word.lower(), list(low), n=n, cutoff=0.5)]
    if not m:
        lw = word.lower()
        m = [c for c in cands if lw in c.lower() or c.lower() in lw][:n]
    return m


def _user_frames(tb):
    frames = []
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == FILENAME:
            frames.append((tb.tb_frame, tb.tb_lineno))
        tb = tb.tb_next
    return frames


def suggest(exc, tree, lines, tb):
    """Return list of hint strings computed from the live Blender data."""
    hints = []
    msg = str(exc)
    frames = _user_frames(tb)
    frame, lineno = frames[-1] if frames else (None, None)
    line_nodes = []
    if tree is not None and lineno:
        for n in ast.walk(tree):
            if getattr(n, "lineno", None) is not None and n.lineno <= lineno <= getattr(n, "end_lineno", n.lineno):
                line_nodes.append(n)

    mm = re.search(r"No module named '([\w.]+)'", msg)
    if mm:
        pkg = mm.group(1).split(".")[0]
        hints.append(f"'{pkg}' is missing in this Blender's Python ({sys.executable}). Linux distro builds often lack "
                     f"numpy etc.: use the blender.org build, or run: \"{sys.executable}\" -m pip install {pkg}")
    if "OpenImageDenoise" in msg or "OpenImageDenoiser" in msg:
        hints.append("this build has no OIDN: C.scene.cycles.use_denoising = False (vb.render does this automatically)")

    if isinstance(exc, AttributeError):
        mv = re.search(r"module '[\w.]*\bvb' has no attribute '(\w+)'", msg)
        if mv:
            from . import vb as _vb
            a = mv.group(1).lower()
            pre = [n for n in _vb.__all__ if len(n) > 2 and (a.startswith(n) or n.startswith(a))]
            c = list(dict.fromkeys(pre + list(_close(mv.group(1), set(_vb.__all__)) or [])))[:5]
            hints.append((f"vb has: {', '.join(c)}; " if c else "") + "vb.help() lists all helpers")
        m = re.search(r"'(\w+)' object has no attribute '(\w+)'", msg)
        if m:
            tname, attr = m.groups()
            cands = set()
            for n in line_nodes:
                if isinstance(n, ast.Attribute) and n.attr == attr:
                    try:
                        cands = _names_of(_eval_in_frame(n.value, frame))
                        break
                    except Exception:
                        pass
            if not cands:
                t = getattr(bpy.types, tname, None)
                if t is not None:
                    cands = _names_of(t)
            if cands:
                c = _close(attr, cands)
                if c:
                    hints.append(f"{tname} has: " + ", ".join(c))
    if isinstance(exc, KeyError) or "not found" in msg:
        m = re.search(r'key "([^"]+)" not found', msg) or re.search(r"KeyError: '([^']+)'", msg)
        key = m.group(1) if m else (exc.args[0] if isinstance(exc, KeyError) and exc.args and isinstance(exc.args[0], str) else None)
        if key:
            for n in line_nodes:
                if isinstance(n, ast.Subscript):
                    sl = n.slice
                    if isinstance(sl, ast.Constant) and sl.value == key:
                        try:
                            coll = _eval_in_frame(n.value, frame)
                            keys = list(coll.keys()) if hasattr(coll, "keys") else []
                            if hasattr(coll, "__iter__") and not keys:
                                keys = [getattr(x, "name", "") for x in coll]
                            ids = []
                            try:
                                ids = [getattr(x, "identifier", "") for x in coll]
                            except Exception:
                                pass
                            c = _close(key, set(keys) | set(i for i in ids if i))
                            if c:
                                hints.append(f"did you mean: {', '.join(repr(x) for x in c)}")
                            elif keys:
                                hints.append("available: " + ", ".join(repr(k) for k in keys[:25]) + (" ..." if len(keys) > 25 else ""))
                            break
                        except Exception:
                            pass
    if isinstance(exc, TypeError) and "keyword" in msg and "unrecognized" in msg:
        m = re.search(r'keyword "(\w+)" unrecognized', msg)
        if m:
            kw = m.group(1)
            for n in line_nodes:
                if isinstance(n, ast.Call):
                    try:
                        fn = _eval_in_frame(n.func, frame)
                        rna = fn.get_rna_type()
                        params = [p.identifier for p in rna.properties if p.identifier != "rna_type"]
                        c = _close(kw, params)
                        hints.append(f"params: {', '.join(c) if c else ', '.join(params[:20])}")
                        break
                    except Exception:
                        pass
    if isinstance(exc, TypeError) and "enum" in msg and "not found in" in msg:
        m = re.search(r'enum "([^"]+)" not found in \((.*)\)', msg)
        if m:
            val, items = m.group(1), [x.strip().strip("'") for x in m.group(2).split(",")]
            c = _close(val, items)
            if c:
                hints.append(f"did you mean: {', '.join(c)}")
    if isinstance(exc, RuntimeError) and "poll() failed" in msg:
        hints.append("operator needs a different context/mode: prefer the data API (vb.* helpers), "
                     "or `with vb.ctx(): bpy.ops...`; edit-mode ops need vb.edit(obj)")
    if isinstance(exc, ReferenceError) or "has been removed" in msg:
        hints.append("stale reference (object deleted, undo or file load): re-fetch it, e.g. D.objects['Name']")
    if isinstance(exc, NameError):
        m = re.search(r"name '(\w+)' is not defined", msg)
        if m:
            import builtins
            c = _close(m.group(1), list(namespace().keys()) + dir(builtins))
            if c:
                hints.append("names: " + ", ".join(c))
    return hints


# one indented line per repetition (no optional newline): linear time even when no exception line follows
_RX_TB = re.compile(r"(?:Error: )?(?:Python: )?Traceback \(most recent call last\):\n(?:[ \t][^\n]*\n)*?(\w[\w.]*(?:Error|Exception|Exit|Interrupt)\b[^\n]*)", re.M)
_RX_FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
# a traceback whose exception line is missing (Blender truncates long operator reports)
_RX_TB_CUT = re.compile(r"(?:Error: )?(?:Python: )?Traceback \(most recent call last\):\n(?:[ \t][^\n]*(?:\n|$))*", re.M)


def squash_tracebacks(text):
    """Replace embedded Python tracebacks with their innermost frame + exception line (saves tokens)."""
    def rep(m):
        frames = _RX_FRAME.findall(m.group(0))
        where = ""
        if frames:
            f, ln, fn = frames[-1]
            where = f" (in {f.replace(chr(92), '/').split('/')[-1]}:{ln} {fn})"
        return f"[traceback] {m.group(1).strip()}{where}"

    def rep_cut(m):
        frames = _RX_FRAME.findall(m.group(0))
        f, ln, fn = frames[-1] if frames else ("?", "?", "?")
        return f"[traceback cut off, last frame {f.replace(chr(92), '/').split('/')[-1]}:{ln} {fn}]\n"
    return _RX_TB_CUT.sub(rep_cut, _RX_TB.sub(rep, text))


def format_error(exc, tb, code, tree):
    lines = code.splitlines()
    frames = _user_frames(tb)
    loc = ""
    if frames:
        ln = frames[-1][1]
        src = lines[ln - 1].strip() if 0 < ln <= len(lines) else ""
        loc = f" @L{ln}: {src[:160]}"
    elif isinstance(exc, SyntaxError):
        loc = f" @L{exc.lineno}: {(exc.text or '').strip()[:160]}"
    # innermost non-user frame often tells which helper failed
    inner = ""
    tbs = traceback.extract_tb(tb)
    if tbs and tbs[-1].filename != FILENAME and frames:
        fs = tbs[-1]
        fn = fs.filename.replace("\\", "/").split("/")[-1]
        inner = f" (in {fn}:{fs.lineno} {fs.name})"
    msg = squash_tracebacks(str(exc).strip())
    if len(msg) > 600:
        msg = msg[:600] + "..."
    out = f"ERR {type(exc).__name__}: {msg}{loc}{inner}"
    try:
        hints = suggest(exc, tree, lines, tb)
    except Exception:
        hints = []
    for h in hints:
        out += f"\nhint: {h}"
    return out


# ---------------------------------------------------------------- run

class _Tee(io.StringIO):
    pass


_RX_INFO_LOG = re.compile(r"^\d\d:\d\d:\d\d \| INFO: .*\n?", re.M)


def run(code, want_diff=True, max_out=3000, use_lint=True, undo=True):
    """Execute code. Returns (text, ok). The run is logged once (execlog)."""
    t0 = time.perf_counter()
    refused = []
    ok = False
    try:
        text, ok = _run(code, want_diff, max_out, use_lint, undo, refused)
    finally:
        if _ro_touch in bpy.app.handlers.depsgraph_update_post:      # whatever went wrong inside, never leave it
            bpy.app.handlers.depsgraph_update_post.remove(_ro_touch)
        _GUI["active"] = False
        note = execlog.write("exec", code, ok, (time.perf_counter() - t0) * 1000, guard.tier(), refused)
    return (text + "\n" + note if note else text), ok


_RO_NOTED = []      # the read-tier snapshot note shows once per session, not on every call


def _run(code, want_diff, max_out, use_lint, undo, refused):
    t0 = time.perf_counter()
    ns = namespace()
    fixes, hints = [], []
    if use_lint:
        code, fixes, hints = lint.lint(code)
    undo_note = ""
    readonly = guard.tier() == "read"          # tier read: the scene may not change, whatever the code did is undone
    can_undo = False
    if readonly and bpy.app.background:
        from . import checkpoint
        checkpoint._AUTO["off"] = False        # forced: without a snapshot nothing could be undone
        undo_note = checkpoint.auto_push()
        if undo_note:
            if _RO_NOTED:
                undo_note = ""
            else:
                _RO_NOTED.append(1)
        can_undo = "pending" in checkpoint._AUTO
    elif readonly and compat.has_window():
        can_undo = push_undo("VibeBlend read-only")    # the state the changes are taken back to
    elif undo and bpy.app.background:
        from . import checkpoint
        undo_note = checkpoint.auto_push()
    # also used to report partial changes when the code fails (skipped for huge scenes when diff is off)
    before = sceneinfo.snapshot() if want_diff or readonly or len(bpy.data.objects) <= 3000 else None
    rec = None
    ro_first = ""
    props0 = None
    if readonly:
        try:                                     # flush pending updates, then count only what this call changes
            bpy.context.view_layer.update()
        except Exception:
            pass
        props0 = _props_fingerprint()
        _RO["touched"] = False
        if _ro_touch not in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.append(_ro_touch)
    gui_undo = undo and not readonly and compat.has_window() and before is not None
    if gui_undo:  # only a call that changed something gets its own undo step (reads must not fill Blender's history)
        _base_now(before)
        _GUI["active"] = True
        if _ro_touch not in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.append(_ro_touch)
    out = io.StringIO()
    result = None
    ok = True
    err_text = ""
    tree = None
    from .game import protect as _protect
    _protect.runtime.in_call = True  # depsgraph changes until the update below count as AI edits
    try:
        tree = ast.parse(code, FILENAME, "exec")  # kept intact for error hints
        xtree = ast.parse(code, FILENAME, "exec")
        last_expr = None
        if xtree.body and isinstance(xtree.body[-1], ast.Expr):
            last_expr = ast.Expression(xtree.body.pop().value)
        body = compile(xtree, FILENAME, "exec")
        ev = compile(last_expr, FILENAME, "eval") if last_expr is not None else None
        ovr = compat.view3d_override() if compat.has_window() else None
        cm = bpy.context.temp_override(**ovr) if ovr else contextlib.nullcontext()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), cm, guard.user_code() as rec:
            exec(body, ns)
            if ev is not None:
                result = eval(ev, ns)
    except SystemExit:
        ok = False
        err_text = "ERR SystemExit (ignored)"
    except BaseException as e:  # noqa: BLE001 - we report everything
        ok = False
        err_text = format_error(e, e.__traceback__, code, tree)
    # headless Blender has no event loop: evaluate the depsgraph so matrix_world/dimensions are fresh
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    _protect.runtime.in_call = False
    if _ro_touch in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_ro_touch)
    parts = []
    printed = out.getvalue()
    # Blender prints deprecation warnings per call; keep them short
    if printed:
        printed = re.sub(r"<vb>:(\d+): DeprecationWarning: ", r"warn L\1: ", printed)
        printed = _RX_INFO_LOG.sub("", printed)  # importer chatter (glTF/FBX "HH:MM:SS | INFO: ...")
        if "Traceback (most recent call last)" in printed:
            printed = squash_tracebacks(printed)
            if err_text:  # the operator error repeats what was printed: keep it once
                printed = "\n".join(ln for ln in printed.splitlines() if ln.strip() and ln.strip() not in err_text
                                     and not ln.startswith("[traceback cut off"))
        parts.append(trunc(printed.rstrip(), max_out))
    if ok and result is not None:
        if isinstance(result, str) and ("\n" in result or len(result) > 80):
            parts.append(trunc(result, max_out))  # plain text (e.g. vb.help()) without repr escaping
        else:
            parts.append("=> " + trunc(short_repr(result), max_out))
    if not ok:
        parts.append(err_text)
        for h in hints:
            parts.append("hint: " + h)
    refused.extend(rec.refused if rec is not None else ())
    for w in (rec.refused[:3] if rec is not None else ()):   # a refusal the code swallowed still shows
        if w not in err_text:
            parts.append("refused: " + w)
    if fixes:
        parts.append("autofix: " + "; ".join(fixes))
    d = ""
    if before is not None and (want_diff or not ok or readonly):
        try:
            after = sceneinfo.snapshot()
            d = sceneinfo.diff(before, after)
            if readonly:
                ro_first, d = (d.splitlines()[0] if d else ""), ""   # one line below instead of the diff
            if d and not ok:
                d = ("partial changes before the error (kept; re-running may duplicate them):\n" + d)
            if d:
                parts.append(d)
            if d and ok and want_diff and os.environ.get("VIBEBLEND_AUTOCHECK", "1") != "0":
                bo, ao = before["objs"], after["objs"]
                moved = [n for n, st in ao.items() if st.get("insc") and (n not in bo or _moved(bo[n], st))]
                tb = before["trees"]
                mats = {k[4:] for k, v in after["trees"].items() if k.startswith("mat:") and tb.get(k) != v}
                mats |= {m for n, st in ao.items() if st.get("insc") and (n not in bo or bo[n].get("mats") != st.get("mats"))
                         for m in st.get("mats", ()) if m}
                groups = [k[3:] for k, v in after["trees"].items() if k.startswith("ng:") and tb.get(k) != v]
                if moved or mats or groups:
                    from . import doctor
                    try:
                        if groups:  # an edited node group: re-check the materials that use it
                            mats |= doctor.mats_using(groups)
                        parts.append(doctor.quick_check(moved, mats))
                    except Exception:  # a lint must never break exec
                        pass
        except Exception as e:  # pragma: no cover
            parts.append(f"(diff failed: {e})")
    if readonly:                                 # the diff is a fingerprint: no coordinates, no custom properties
        from . import checkpoint
        touched = _RO["touched"] or (bpy.app.background and bool(checkpoint._AUTO.get("touched")))
        ro_first = read_reason(ro_first, props0 != _props_fingerprint(), touched)
    if (undo or readonly) and bpy.app.background:
        from . import checkpoint
        checkpoint.auto_commit(changed=bool(d) or bool(ro_first))
    if readonly and ro_first:
        parts.append(_undo_readonly(ro_first, before, can_undo, rec.ops if rec is not None else 0))
    elif undo and compat.has_window() and not readonly:
        if not gui_undo or _changed_since_base():
            push_undo("VibeBlend exec")
    _GUI["active"] = False
    if undo_note:
        parts.append(undo_note)
    dt = time.perf_counter() - t0
    if dt > 2:
        parts.append(f"({dt:.1f}s)")
    text = "\n".join(p for p in parts if p) or "ok"
    return text, ok


_RO = {"touched": False}      # a depsgraph update happened during this read-tier call (headless and window alike)
_GUI = {"active": False, "snap": None, "props": None}   # window: the state at the last undo point of this call


def _base_now(snap=None):
    """Window: the current state becomes the baseline the end of the call is compared with."""
    try:
        bpy.context.view_layer.update()         # flush pending updates first: they belong to what came before
    except Exception:
        pass
    _GUI["snap"] = sceneinfo.snapshot() if snap is None else snap
    _GUI["props"] = _props_fingerprint()
    _RO["touched"] = False


def _changed_since_base():
    """Window: did the call change anything since the baseline (scene diff, custom properties, any depsgraph
    update)? On doubt: yes, so the change gets its own undo step."""
    try:
        if sceneinfo.diff(_GUI["snap"], sceneinfo.snapshot()) or _props_fingerprint() != _GUI["props"]:
            return True
    except Exception:
        return True
    return bool(_RO["touched"])


def step_undo_point(msg):
    """An undo point set by a step inside a call: the call's own undo step then covers only what comes after it."""
    push_undo(msg)
    if _GUI["active"]:
        _base_now()


@bpy.app.handlers.persistent
def _ro_touch(*_):
    _RO["touched"] = True


def read_reason(first, props_changed, touched):
    """Why tier read must undo: the scene diff's first line, else custom properties, else any depsgraph update."""
    if first:
        return first
    if props_changed:
        return "custom properties changed"
    return "scene data changed" if touched else ""


def _plain(v):
    if hasattr(v, "to_list"):                    # IDPropertyArray
        return [_plain(x) for x in v.to_list()]
    if hasattr(v, "to_dict"):                    # IDPropertyGroup
        return {k: _plain(x) for k, x in v.to_dict().items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


_PROP_COLLS = ("scenes", "objects", "meshes", "materials", "collections", "worlds", "cameras", "lights", "images",
               "node_groups", "texts", "actions", "armatures", "curves", "shape_keys", "textures", "lattices")


def _props_fingerprint():
    """Custom properties of every datablock (the scene diff does not see them)."""
    out = {}
    for attr in _PROP_COLLS:
        for idb in getattr(bpy.data, attr, ()):
            try:
                out[(attr, idb.name)] = repr(_plain({k: v for k, v in idb.items()}))
            except Exception:
                pass
    return out


def undo_window(unchanged, bound, undo_fn):
    """Walk the undo stack back until unchanged() says the scene is as before; at most `bound` steps (the steps the
    code's operators pushed, plus our marker). True when the scene is back."""
    for _ in range(bound):
        undo_fn()
        if unchanged():
            return True
    return unchanged()


def _undo_readonly(first, before, can_undo, ops=0):
    """Tier read: take back what the code changed. Headless: the checkpoint snapshot; window: the undo stack."""
    try:
        if not can_undo:
            raise RuntimeError("no snapshot")
        if bpy.app.background:
            from . import checkpoint
            msg = checkpoint.undo(1)
            if msg.startswith(("nothing", "cannot")):    # reported, not raised
                raise RuntimeError(msg)
            if checkpoint._REDO:                         # redo must not bring the forbidden changes back
                checkpoint._rm([checkpoint._REDO.pop()])
        else:
            if not push_undo("VibeBlend read-only end"):  # without it ed.undo would skip our marker
                raise RuntimeError("no undo push")

            def unchanged():
                return not sceneinfo.diff(before, sceneinfo.snapshot())

            def step_back():
                ovr = compat.view3d_override()
                if ovr:
                    with bpy.context.temp_override(**ovr):
                        bpy.ops.ed.undo()
                else:
                    bpy.ops.ed.undo()
            if not undo_window(unchanged, ops + 1, step_back):
                raise RuntimeError("the scene differs after undo")
        drop_stale_refs()
    except Exception as e:  # noqa: BLE001
        return f"read-only: changes could NOT be undone ({type(e).__name__}: {e}); first change: {first}"
    return f"read-only: changes undone ({first})"


def _moved(a, b):
    return any(a.get(k) != b.get(k) for k in ("loc", "rot", "scl", "geo", "modsig", "par"))


def push_undo(msg):
    try:
        ovr = compat.view3d_override()
        if ovr:
            with bpy.context.temp_override(**ovr):
                bpy.ops.ed.undo_push(message=msg)
        else:
            bpy.ops.ed.undo_push(message=msg)
        return True
    except Exception:
        return False
