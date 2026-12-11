"""Ledger next to the .blend (<stem>.vibeblend/ledger.json): step records, jobs, last-seen names, file store.

Unsaved files use <temp>/vibeblend/unsaved_<pid>_<token>_<n>/, moved next to the file on its first save (the
random token per process: Windows reuses process ids, and a leftover folder must not hand an old session's
assets to a new one)."""
import json
import os
import shutil
import tempfile
import time
import uuid

import bpy

from .. import guard, pids
from .store import Store

SCHEMA = 1
UNSAVED_KEEP_S = 86400.0  # a dead session's unsaved ledger stays a day (recovery, a look inside), then it is swept


def blender_version():
    return "%d.%d.%d" % tuple(bpy.app.version[:3])
_STATE = {"ledger": None, "session": 0, "token": uuid.uuid4().hex[:8], "swept": False}


def sweep_unsaved(now=None):
    """Delete unsaved ledgers of processes that no longer run, older than UNSAVED_KEEP_S: their file was never
    saved, so nothing can reach them again (test runs and closed sessions otherwise pile them up in temp)."""
    base = os.path.join(tempfile.gettempdir(), "vibeblend")
    now = time.time() if now is None else now
    n = 0
    try:
        names = os.listdir(base)
    except OSError:
        return 0
    for name in names:
        parts = name.split("_")
        if parts[0] != "unsaved" or len(parts) < 3:
            continue
        try:
            pid = int(parts[1])
        except ValueError:
            continue
        p = os.path.join(base, name)
        try:
            old = now - os.path.getmtime(p) > UNSAVED_KEEP_S
        except OSError:
            continue
        if old and pid != os.getpid() and not pids.alive(pid):
            with guard.trusted():
                shutil.rmtree(p, ignore_errors=True)
            n += 1
    return n


def _root_for(filepath):
    if filepath:
        d, f = os.path.split(os.path.abspath(filepath))
        return os.path.join(d, os.path.splitext(f)[0] + ".vibeblend")
    name = f"unsaved_{os.getpid()}_{_STATE['token']}_{_STATE['session']}"
    return os.path.join(tempfile.gettempdir(), "vibeblend", name)


class Ledger:
    def __init__(self, root):
        self.root = root
        guard.add_managed(root)          # the ledger folder is ours: writes there are never refused
        self.store = Store(root)
        self.data = {"schema": SCHEMA, "assets": {}, "jobs": {}, "names": {}}
        p = self.file
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                self.data.update(json.load(f))

    @property
    def file(self):
        return os.path.join(self.root, "ledger.json")

    @property
    def jobs(self):
        return self.data["jobs"]

    @property
    def names(self):
        return self.data["names"]

    def asset(self, uid):
        """Record of an asset (created on first use): {'name', 'steps': {key: rec}, 'explicit': {...}}."""
        return self.data["assets"].setdefault(uid, {"name": None, "steps": {}})

    def step(self, asset_uid, key):
        return self.asset(asset_uid)["steps"].get(key)

    def set_step(self, asset_uid, key, rec):
        """rec gets the Blender version it was made with (kept when a record is only updated): input keys hold
        major.minor, so a patch release keeps every result and vb.status names the change."""
        rec.setdefault("blender", blender_version())
        self.asset(asset_uid)["steps"][key] = rec

    def drop_step(self, asset_uid, key):
        self.asset(asset_uid)["steps"].pop(key, None)

    def save(self):
        os.makedirs(self.root, exist_ok=True)
        tmp = f"{self.file}.{uuid.uuid4().hex[:8]}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, sort_keys=True)
        for _ in range(100):  # Windows: a reader (sync client, virus scanner) holding ledger.json refuses the rename
            try:
                os.replace(tmp, self.file)
                return
            except PermissionError:
                time.sleep(0.02)
        os.replace(tmp, self.file)


def current():
    """The ledger of the open file (re-resolved when the file path changes)."""
    root = _root_for(bpy.data.filepath)
    led = _STATE["ledger"]
    if led is None or os.path.normcase(led.root) != os.path.normcase(root):
        if not _STATE["swept"]:  # once per process
            _STATE["swept"] = True
            sweep_unsaved()
        led = _STATE["ledger"] = Ledger(root)
    return led


def _move_tree(src, dst, keep_src):
    if not os.path.isdir(src):
        return
    from .store import copy_new, remove_tree
    if not keep_src and not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        try:
            os.rename(src, dst)
            return
        except OSError:
            # another drive (Windows: the temp folder on C:, the .blend on D:): copy, then remove. Not shutil.move,
            # whose rmtree stops at the read-only store files on Windows, inside the save handler
            pass
    shutil.copytree(src, dst, dirs_exist_ok=True, copy_function=copy_new)
    if not keep_src:
        remove_tree(src)


def _remap_images(old_root, new_root):
    """Point images that live in old_root (the store) at the same files under new_root."""
    o = os.path.normcase(os.path.normpath(old_root)) + os.sep
    n = 0
    for img in bpy.data.images:
        if img.library or not img.filepath:
            continue
        p = os.path.normpath(bpy.path.abspath(img.filepath))
        if os.path.normcase(p).startswith(o):
            img.filepath = os.path.join(new_root, p[len(o):])
            n += 1
    return n


def on_save_pre(filepath):
    """Before writing: images from the store already point at the ledger's new location (moved in on_save_post)."""
    led = _STATE["ledger"]
    if led is None or not filepath:
        return
    new_root = _root_for(filepath)
    if os.path.normcase(led.root) != os.path.normcase(new_root):
        _remap_images(led.root, new_root)


def on_save_post(filepath=None):
    """After saving: an unsaved ledger moves next to the file; 'save as' copies the old ledger to the new place.
    'Save copy' (the open file keeps its path, or stays unsaved): the copy gets its own copy of the ledger and
    store, and the images of the running session point back at the current store."""
    led = _STATE["ledger"]
    if led is None:
        return
    if filepath and (not bpy.data.filepath or os.path.normcase(os.path.abspath(filepath))
                     != os.path.normcase(os.path.abspath(bpy.data.filepath))):
        copy_root = _root_for(filepath)
        if os.path.normcase(copy_root) != os.path.normcase(led.root):
            led.save()
            _move_tree(led.root, copy_root, keep_src=True)
            _remap_images(copy_root, led.root)
        return
    new_root = _root_for(bpy.data.filepath)
    if os.path.normcase(led.root) == os.path.normcase(new_root):
        return
    was_unsaved = os.path.basename(led.root).startswith("unsaved_")
    led.save()
    _move_tree(led.root, new_root, keep_src=not was_unsaved)
    _STATE["ledger"] = Ledger(new_root)


def on_load_post():
    """A newly loaded or new unsaved file gets its own ledger."""
    _STATE["session"] += 1
    _STATE["ledger"] = None
