"""Named checkpoints of the whole scene state: try something risky, roll back cheaply.

save: writes a compressed-free copy of the .blend to the temp dir (does not change the open file).
restore: appends the scenes from the checkpoint and swaps them in. The open file keeps its path,
so Ctrl+S still saves to the user's file.
"""
import atexit
import json
import os
import tempfile
import time

import bpy

from .pids import alive as _pid_alive  # never os.kill(pid, 0): it terminates the process on Windows

_DIR = os.path.join(tempfile.gettempdir(), "vibeblend", "checkpoints")
os.makedirs(_DIR, exist_ok=True)


def _sweep_stale(max_age=12 * 3600):
    """Undo snapshots of instances that were killed (no atexit) pile up: drop old ones of dead processes."""
    now, mine = time.time(), str(os.getpid())
    for f in os.listdir(_DIR):
        parts = f.split("_")  # _undo_PID_SEQ.blend[.fake] / _safe_PID.json
        pid = parts[2].split(".")[0] if parts[0] == "" and len(parts) > 2 and parts[1] in ("undo", "safe") else ""
        if pid.isdigit() and pid != mine and not _pid_alive(int(pid)):
            p = os.path.join(_DIR, f)
            try:
                if now - os.path.getmtime(p) > max_age:
                    os.remove(p)
            except OSError:
                pass


_sweep_stale()
_INDEX = {}
_PREFIX = "⁣vbold⁣"

_ID_COLLS = ("scenes", "objects", "meshes", "curves", "materials", "node_groups", "worlds", "cameras", "lights",
             "collections", "images", "textures", "actions", "armatures", "lattices", "metaballs", "grease_pencils",
             "particles", "volumes", "pointclouds", "hair_curves", "speakers", "lightprobes", "shape_keys", "masks",
             "movieclips", "sounds", "cache_files", "paint_curves", "linestyles", "texts", "fonts")


def _path(name):
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)[:60] or "ckpt"
    return os.path.join(_DIR, f"{safe}.blend")


def _local_ids():
    for attr in _ID_COLLS:
        if attr == "shape_keys":  # owned by their mesh/curve/lattice: written, appended and freed with it
            continue
        coll = getattr(bpy.data, attr, None)
        if coll is None:
            continue
        for idb in coll:
            if idb.library is None and not (attr == "images" and idb.type in ("RENDER_RESULT", "COMPOSITING")) \
                    and not (attr == "fonts" and idb.filepath == "<builtin>"):
                yield attr, idb


def _write(p):
    """Write every local data-block (also unused ones, e.g. a material not assigned yet) to p.
    All are stored with a fake user so nothing is dropped; the real fake-user flags go to p + '.fake'."""
    ids, fake = set(), []
    for attr, idb in _local_ids():
        ids.add(idb)
        if idb.use_fake_user:
            fake.append(f"{attr}\t{idb.name}")
    bpy.data.libraries.write(p, ids, path_remap="ABSOLUTE", fake_user=True, compress=False)
    with open(p + ".fake", "w", encoding="utf-8") as f:
        f.write("\n".join(fake))


def save(name="auto"):
    p = _path(name)
    t = time.time()
    _write(p)
    _INDEX[name] = (p, time.time())
    return f"checkpoint '{name}' saved ({os.path.getsize(p) // 1024} KB, {time.time() - t:.2f}s)"


def listing():
    if not _INDEX:
        # pick up files from previous sessions
        for f in sorted(os.listdir(_DIR)):
            if f.endswith(".blend") and not f.startswith("_undo_"):
                _INDEX[f[:-6]] = (os.path.join(_DIR, f), os.path.getmtime(os.path.join(_DIR, f)))
    if not _INDEX:
        return "no checkpoints"
    now = time.time()
    return "\n".join(f"{n} ({int(now - ts)}s ago)" for n, (p, ts) in sorted(_INDEX.items(), key=lambda kv: kv[1][1]))


def delete(name):
    p, _ = _INDEX.pop(name, (_path(name), 0))
    if os.path.exists(p):
        os.remove(p)
    return f"deleted '{name}'"


def _windows():
    try:
        return list(bpy.context.window_manager.windows)
    except Exception:
        return []


# ---------------------------------------------------------------- headless undo/redo
# Background Blender has no undo stack. Before each exec we write a quick snapshot (ring buffer);
# if one takes longer than the budget (big scene), auto snapshots switch off and say so once.
_UNDO, _REDO = [], []
_AUTO = {"max": 10, "budget": 0.35, "off": False, "seq": 0, "note": ""}


def _snap():
    _AUTO["seq"] += 1
    p = os.path.join(_DIR, f"_undo_{os.getpid()}_{_AUTO['seq']}.blend")
    _write(p)
    return p


def _rm(paths):
    for p in paths:
        for f in (p, p + ".fake"):
            try:
                os.remove(f)
            except OSError:
                pass


_LAST = "before your last scene-changing python call (its changes are lost)"
_NOW = "the last state (nothing lost)"


def _set_cur(p):
    """Remember a snapshot that equals the current scene, so a crash restore loses nothing."""
    old = _AUTO.get("cur")
    if old and old != p and old not in _UNDO and old not in _REDO:
        _rm([old])
    _AUTO["cur"] = p


def safe_file(pid=None):
    """Pointer to the newest snapshot on disk; the MCP bridge reads it to restore after a crash or hang."""
    return os.path.join(_DIR, f"_safe_{pid or os.getpid()}.json")


def _set_safe(path, label=_LAST):
    try:
        if path:
            with open(safe_file(), "w", encoding="utf-8") as f:
                json.dump({"path": path, "label": label}, f)
        elif os.path.exists(safe_file()):
            os.remove(safe_file())
    except OSError:
        pass


atexit.register(lambda: (_rm(_UNDO + _REDO + [p for p in (_AUTO.get("pending"), _AUTO.get("cur")) if p]), _set_safe(None)))


@bpy.app.handlers.persistent
def _touch(*_):
    _AUTO["touched"] = True


def auto_push():
    """Snapshot before an exec (background mode only); kept by auto_commit() only if the exec changed
    something, so read-only calls don't fill the undo stack. Returns a one-time note or ''."""
    if _AUTO["off"]:
        _set_safe(None)  # no snapshots any more: a crash restore would bring back an old state
        return ""
    if _touch not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_touch)
    try:  # flush updates left by other commands (view, restore) so they don't count as this exec's change
        bpy.context.view_layer.update()
    except Exception:
        pass
    t = time.perf_counter()
    try:
        _AUTO["pending"] = _snap()
    except Exception as e:  # noqa: BLE001
        _AUTO["off"] = True
        return f"(auto undo off: snapshot failed: {e})"
    _AUTO["touched"] = False
    _set_safe(_AUTO["pending"], "the state before the call that failed")
    dt = time.perf_counter() - t
    if dt > _AUTO["budget"]:
        _AUTO["off"] = True
        return f"(auto undo snapshots off after this one: scene save took {dt:.2f}s; use checkpoint save/restore)"
    return ""


def auto_commit(changed=False):
    """After the exec: keep the pending snapshot as an undo step if anything changed, else drop it."""
    p = _AUTO.pop("pending", None)
    if p is None:
        return
    if not (changed or _AUTO.get("touched")):
        _set_cur(p)  # nothing changed: the snapshot is the current scene
        _set_safe(p, _NOW)
        return
    _UNDO.append(p)
    _rm(_UNDO[:-_AUTO["max"]])
    del _UNDO[:-_AUTO["max"]]
    _rm(_REDO)
    _REDO.clear()
    _set_cur(None)
    _set_safe(p)


def undo(steps=1, redo=False):
    src, dst = (_REDO, _UNDO) if redo else (_UNDO, _REDO)
    word = "redo" if redo else "undo"
    if not src:
        return f"nothing to {word}" + (" (auto snapshots are off)" if _AUTO["off"] and not redo else "")
    steps = max(1, min(int(steps), len(src)))
    if not os.path.exists(src[-steps]):
        return f"cannot {word}: its snapshot was deleted from the temp folder"
    dst.append(_snap())  # current state, so the opposite direction can come back
    for _ in range(steps - 1):
        dst.append(src.pop())
    target = src.pop()
    msg = _restore_path(target, f"{word} x{steps}")
    _set_cur(target)
    try:  # the swap itself tags the depsgraph: flush now so the next exec isn't counted as a change
        bpy.context.view_layer.update()
    except Exception:
        pass
    _AUTO["touched"] = False
    _set_safe(target, _NOW)
    return msg + f" ({len(_UNDO)} undo / {len(_REDO)} redo left)"


def recover(path, label):
    """Load a snapshot left by a crashed / killed instance (called by the MCP bridge after a restart)."""
    p = os.path.abspath(path)
    if os.path.dirname(p) != os.path.abspath(_DIR) or not p.endswith(".blend") or not os.path.exists(p):
        return f"no snapshot to recover at {path}"
    msg = _restore_path(p, f"restored {label}")
    if bpy.app.background and not _AUTO["off"]:
        try:  # a second crash before the next change should not lose the recovered scene
            bpy.context.view_layer.update()
            cur = _snap()
            _set_cur(cur)
            _set_safe(cur, _NOW)
        except Exception:
            pass
    return msg


def restore(name="auto"):
    p = _INDEX.get(name, (_path(name), 0))[0]
    if not os.path.exists(p):
        return f"no checkpoint '{name}'. {listing()}"
    msg = _restore_path(p, f"restored '{name}'")
    if bpy.app.background:
        _set_cur(None)
        _set_safe(p, f"checkpoint '{name}' (your last restore; later changes are lost)")
    return msg


def _restore_path(p, label):
    if not os.path.exists(p):
        raise FileNotFoundError(f"snapshot {os.path.basename(p)} is missing (deleted from the temp folder?)")
    t = time.time()
    active_name = bpy.context.scene.name
    old = []
    for attr, idb in list(_local_ids()):
        try:
            idb.name = _PREFIX + idb.name
            old.append(idb)
        except Exception:
            pass
    with bpy.data.libraries.load(p, link=False) as (src, dst):
        for attr in _ID_COLLS:
            if hasattr(src, attr) and hasattr(dst, attr):
                names = [n for n in getattr(src, attr)]
                if names:
                    setattr(dst, attr, names)
    new_active = bpy.data.scenes.get(active_name) or next((s for s in bpy.data.scenes if not s.name.startswith(_PREFIX)), None)
    for win in _windows():
        if new_active is not None:
            win.scene = new_active
    for idb in old:
        try:
            idb.use_fake_user = False
        except Exception:
            pass
    try:
        bpy.data.batch_remove(old)
    except Exception:
        for idb in old:
            try:
                getattr(bpy.data, _coll_name(idb)).remove(idb)
            except Exception:
                pass
    # appended text objects bring a copy of the built-in font: point them back at the original
    builtin = sorted((f for f in bpy.data.fonts if f.filepath == "<builtin>"), key=lambda f: len(f.name))
    for f in builtin[1:]:
        try:
            f.user_remap(builtin[0])
            bpy.data.fonts.remove(f)
        except Exception:
            pass
    # put back the original fake-user flags (append does not keep them reliably)
    fake = set()
    if os.path.exists(p + ".fake"):
        with open(p + ".fake", encoding="utf-8") as f:
            fake = {tuple(ln.split("\t", 1)) for ln in f.read().splitlines() if "\t" in ln}
    for attr, idb in _local_ids():
        want = (attr, idb.name) in fake
        if idb.use_fake_user != want:
            try:
                idb.use_fake_user = want
            except Exception:
                pass
    survivors = []
    for attr, idb in list(_local_ids()):
        if idb.name.startswith(_PREFIX):
            idb.name = idb.name[len(_PREFIX):]
            survivors.append(f"{attr}:{idb.name}")
    from . import executor
    executor.drop_stale_refs()
    return f"{label} ({time.time() - t:.2f}s)" + (f"; could not remove: {', '.join(survivors[:8])}" if survivors else "")


def _coll_name(idb):
    for attr in _ID_COLLS:
        coll = getattr(bpy.data, attr, None)
        if coll is not None and idb.name in coll and coll[idb.name] == idb:
            return attr
    return "objects"
