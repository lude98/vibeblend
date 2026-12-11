"""Shadow build and swap: a step builds new datablocks/files under temporary names, then commit() swaps them in.

Source edits (modifier stack, UV layers) are backed up first. Any exception inside the with-block rolls everything back
(new datablocks deleted, staged files dropped, backups restored) and re-raises as TxnFailed. The previous published
state, other assets and the file store stay untouched until a successful swap."""
import os
import shutil
import time
import uuid

import numpy as np

import bpy

from . import ids, ledger

TMP = "~vbtmp~"
HIST = "~vbhist~"
_SKIP_MOD = {"rna_type", "name", "type", "persistent_uid", "is_active", "is_override_data", "execution_time",
             "use_pin_to_last", "show_expanded"}


def load_tiled(store, name, hashes, colorspace):
    """Tiled image name (UDIM 1001 + k = hashes[k], store files) -> the image. Blender reads the tiles of a tiled image
    from one folder by name: the files are copied once to <store>/udim/<digest>/<name>.<1001 + k>.<ext> (inside the
    ledger folder, so they move with it on save)."""
    from . import facets
    srcs = [store.path(h) for h in hashes]
    if None in srcs:
        raise TxnFailed(f"{name}: a UDIM tile is missing from the store")
    ext = os.path.splitext(srcs[0])[1]
    d = os.path.join(store.root, "store", "udim", facets.combine(name, *hashes)[:16])
    os.makedirs(d, exist_ok=True)
    restore_tiles(store, [os.path.join(d, f"{name}.{1001 + k}{ext}") for k in range(len(hashes))], hashes)
    img = bpy.data.images.get(name)
    if img is None:
        img = bpy.data.images.load(os.path.join(d, f"{name}.1001{ext}"), check_existing=False)
        img.name = name
    img.source = "TILED"
    img.filepath = os.path.join(d, f"{name}.<UDIM>{ext}")
    want = {1001 + k for k in range(len(hashes))}
    for t in [t for t in img.tiles if t.number not in want]:
        img.tiles.remove(t)
    have = {t.number for t in img.tiles}
    for num in sorted(want - have):
        img.tiles.new(tile_number=num)
    img.reload()
    img.colorspace_settings.name = colorspace
    img["vb_gen"] = True
    return img


def restore_tiles(store, paths, hashes):
    """Copy the stored tiles (hashes) to paths where a file is missing or not the stored one (Image > Save in the
    image editor writes the painted tiles over these copies)."""
    from . import facets
    for dst, h in zip(paths, hashes):
        src = store.path(h)
        if src is None or (os.path.isfile(dst) and facets.file(dst) == h):
            continue
        tmp = dst + ".tmp"
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)


def images_of(L, steps):
    """{image name: [store hash, colorspace]} of the generated images the step records point at."""
    out = {}
    for rec in steps.values():
        for name, h in (rec.get("files") or {}).items():  # h: a store hash, or the tiles' hashes (UDIM)
            img = bpy.data.images.get(name) if isinstance(h, (str, list)) else None
            if img is not None and img.get("vb_gen"):
                out[name] = [h, img.colorspace_settings.name]
    return out


def restore_images(L, before, now):
    """Bring the generated images back to before ({name: [hash, colour space]}, from images_of); images only in
    now go."""
    for name in sorted(set(now) | set(before)):
        img = bpy.data.images.get(name)
        if name not in before:
            if img is not None and img.get("vb_gen"):
                bpy.data.images.remove(img)
            continue
        h, cs = before[name]
        if isinstance(h, list):  # UDIM: a tiled image
            if all(L.store.path(x) for x in h):
                load_tiled(L.store, name, h, cs)
            continue
        p = L.store.path(h)
        if p is None:
            continue
        if img is None:
            img = bpy.data.images.load(p, check_existing=False)
            img.name = name
        elif bpy.path.abspath(img.filepath) != p:
            if img.source == "TILED":
                img.source = "FILE"
            img.filepath = p
            img.reload()
        img.colorspace_settings.name = cs
        img["vb_gen"] = True


class TxnFailed(RuntimeError):
    pass


def _mod_key(m):
    pu = getattr(m, "persistent_uid", None)
    return str(pu) if pu else f"{m.name}|{m.type}"


def _mod_state(m):
    props = {}
    for p in m.bl_rna.properties:
        k = p.identifier
        if k in _SKIP_MOD or p.is_readonly or p.type == "COLLECTION":
            continue
        try:
            v = getattr(m, k)
            props[k] = tuple(v) if hasattr(v, "__len__") and not isinstance(v, (str, bpy.types.ID)) else v
        except Exception:
            pass
    idp = {}
    try:
        for k in m.keys():
            v = m[k]
            idp[k] = v.to_dict() if hasattr(v, "to_dict") else (v.to_list() if hasattr(v, "to_list") else v)
    except (TypeError, AttributeError):
        pass
    return {"key": _mod_key(m), "name": m.name, "type": m.type, "props": props, "idprops": idp}


def _apply_mod_state(m, st):
    if m.name != st["name"]:
        m.name = st["name"]
    props = st["props"]
    if "node_group" in props:  # geometry nodes: group first, then its inputs
        try:
            m.node_group = props["node_group"]
        except Exception:
            pass
    for k, v in props.items():
        if k == "node_group":
            continue
        try:
            if getattr(m, k) != v:
                setattr(m, k, v)
        except Exception:
            pass
    for k, v in st["idprops"].items():
        try:
            m[k] = v
        except Exception:
            pass


class Transaction:
    def __init__(self, asset, step_key, history=False):
        t0 = time.perf_counter()
        self.asset, self.step_key = asset, step_key
        self.history = history  # keep replaced outputs (hidden, fake user) so vb.rollback can bring them back
        self.replaced = {}      # final_name -> history object name
        self.id = uuid.uuid4().hex[:12]
        self.ledger = ledger.current()
        self.store = self.ledger.store
        self._new = []          # datablocks created by this txn
        self._swaps = []        # (old or None, new, final_name, working)
        self._retired = []      # published objects removed at commit
        self._files = []        # (final_name, staged path, colorspace)
        self._mod_backups = {}  # obj -> (stack state, vb_mods prop)
        self._weight_backups = {}  # obj -> (group names, {vertex: [(group index, weight)]})
        self._uv_backups = []   # (mesh, layer, existed, data, active_index)
        self._done = False
        self._working = {}
        self.result = {}
        self.staged = {}        # final_name -> new datablock (for verify before commit)
        self._overhead = time.perf_counter() - t0

    @property
    def elapsed_overhead_ms(self):
        return self._overhead * 1000.0

    # building ------------------------------------------------------------------------------------
    def new_object(self, final_name, data, working=True):
        """New object (temporary name, in the hidden staging collection) that commit() renames to final_name."""
        if data is not None and not data.name.startswith(TMP):
            data.name = TMP + final_name
        o = bpy.data.objects.new(TMP + final_name, data)
        o["vb_gen"] = True
        o["vb_gen_of"] = self.asset.name
        self.asset.staging_collection().objects.link(o)
        self._new.append(o)
        if data is not None and data not in self._new:
            self._new.append(data)
        self.staged[final_name] = o
        self._working[o] = working
        return o

    def retire(self, old):
        """Remove the published object old at commit (to history when the transaction keeps history)."""
        self._retired.append(old)

    def replace(self, old, new, final_name=None):
        """Swap old (or None) for new at commit; new takes final_name (default: the name given to new_object)."""
        final = final_name or (new.name[len(TMP):] if new.name.startswith(TMP) else new.name)
        self._swaps.append((old, new, final, self._working.get(new, True)))

    def new_image_file(self, final_name, src_path, colorspace="Non-Color"):
        """Stage a file for image final_name; commit() moves it into the store and points the image at it."""
        d = self.store.staging(self.id)
        dst = os.path.join(d, final_name + os.path.splitext(src_path)[1].lower())
        shutil.copyfile(src_path, dst)
        self._files.append((final_name, dst, colorspace))
        return dst

    def new_tiled_image_files(self, final_name, src_paths, colorspace="Non-Color"):
        """Stage UDIM tiles 1001, 1002, ... of the tiled image final_name; commit() stores them (result: the list of
        their hashes) and points the image at them (load_tiled)."""
        d = self.store.staging(self.id)
        dsts = []
        for k, src in enumerate(src_paths):
            dsts.append(os.path.join(d, f"{final_name}.{1001 + k}" + os.path.splitext(src)[1].lower()))
            shutil.copyfile(src, dsts[-1])
        self._files.append((final_name, dsts, colorspace))
        return dsts

    def backup_modifiers(self, obj):
        if obj not in self._mod_backups:
            self._mod_backups[obj] = ([_mod_state(m) for m in obj.modifiers], obj.get("vb_mods"))

    def backup_weights(self, obj):
        """Vertex groups (names by index) and every vertex's (group index, weight) pairs, once per object."""
        if obj not in self._weight_backups:
            rows = {v.index: [(g.group, g.weight) for g in v.groups] for v in obj.data.vertices if len(v.groups)}
            self._weight_backups[obj] = ([g.name for g in obj.vertex_groups], rows)

    def backup_uv(self, mesh, layer_name):
        l = mesh.uv_layers.get(layer_name)
        data = None
        if l is not None:
            src = l.uv if hasattr(l, "uv") else l.data
            data = np.empty(len(src) * 2, dtype=np.float32)
            src.foreach_get("vector" if hasattr(l, "uv") else "uv", data)
        self._uv_backups.append((mesh, layer_name, l is not None, data, mesh.uv_layers.active_index))

    # finishing -----------------------------------------------------------------------------------
    def commit(self):
        if self._done:
            return self.result
        t0 = time.perf_counter()
        for old, new, final, _w in self._swaps:
            holder = bpy.data.objects.get(final)
            if holder is not None and holder is not old:
                raise TxnFailed(f"name {final!r} is taken by an object this step does not own")
        for old, new, final, working in self._swaps:
            keep_uid = ids.uid(old, create=False) if old is not None else None
            old_data = old.data if old is not None else None
            if old is not None and self.history:
                hname = f"{HIST}{self.id}~{final}"
                for c in list(old.users_collection):
                    c.objects.unlink(old)
                old.name = hname
                if old_data is not None:
                    old_data.name = hname
                old.use_fake_user = True
                old[ids.PROP] = "hist-" + (keep_uid or "")
                self.replaced[final] = old.name
            elif old is not None:
                bpy.data.objects.remove(old, do_unlink=True)
                if old_data is not None and old_data.users == 0:
                    _remove_id(old_data)
            new.name = final
            if new.data is not None:
                new.data.name = final
            if keep_uid:
                new[ids.PROP] = keep_uid
            self.asset.link_generated(new, working=working)
            self.result[final] = ids.uid(new)
        for old in self._retired:
            name, data = old.name, old.data
            if self.history:
                hname = f"{HIST}{self.id}~{name}"
                for c in list(old.users_collection):
                    c.objects.unlink(old)
                keep_uid = ids.uid(old, create=False)
                old.name = hname
                if data is not None:
                    data.name = hname
                old.use_fake_user = True
                old[ids.PROP] = "hist-" + (keep_uid or "")
                self.replaced[name] = old.name
            else:
                bpy.data.objects.remove(old, do_unlink=True)
                if data is not None and data.users == 0:
                    _remove_id(data)
        for final, path, cs in self._files:
            if isinstance(path, list):
                hs = [self.store.put_file(x) for x in path]
                load_tiled(self.store, final, hs, cs)
                self.result[final] = hs
                continue
            h = self.store.put_file(path)
            p = self.store.path(h)
            img = bpy.data.images.get(final)
            if img is None:
                img = bpy.data.images.load(p, check_existing=False)
                img.name = final
            else:
                if img.source == "TILED":  # the layout went back to one tile
                    img.source = "FILE"
                img.filepath = p
                img.reload()
            img.colorspace_settings.name = cs
            img["vb_gen"] = True
            self.result[final] = h
        self.store.drop_staging(self.id)
        self._done = True
        self._overhead += time.perf_counter() - t0
        return self.result

    def rollback(self, reason=""):
        if self._done:
            return
        t0 = time.perf_counter()
        for idb in reversed(self._new):
            try:
                _remove_id(idb)
            except ReferenceError:
                pass
        for obj, (stack, marks) in self._mod_backups.items():
            _restore_modifiers(obj, stack)
            if marks is None:
                obj.pop("vb_mods", None)
            else:
                obj["vb_mods"] = marks
        for obj, (names, rows) in self._weight_backups.items():
            restore_weights(obj, names, rows)
        for mesh, name, existed, data, active in reversed(self._uv_backups):
            l = mesh.uv_layers.get(name)
            if not existed:
                if l is not None:
                    mesh.uv_layers.remove(l)
                continue
            if l is None:
                l = mesh.uv_layers.new(name=name)
            dst = l.uv if hasattr(l, "uv") else l.data
            dst.foreach_set("vector" if hasattr(l, "uv") else "uv", data)
            mesh.uv_layers.active_index = active
            mesh.update()
        self.store.drop_staging(self.id)
        self._done = True
        self._overhead += time.perf_counter() - t0

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        if et is None:
            try:
                self.commit()
            except Exception as e:
                self.rollback(str(e))
                raise TxnFailed(f"commit failed: {e}") from e
            return False
        self.rollback(str(ev))
        if et is TxnFailed:
            return False
        raise TxnFailed(f"{et.__name__}: {ev}") from ev


def restore_weights(obj, names, rows):
    """Vertex groups of obj back to names (by index) and rows = {vertex: [(group index, weight)]}; JSON keys (the
    history keeps them as text) are fine."""
    obj.vertex_groups.clear()
    groups = [obj.vertex_groups.new(name=n) for n in names]
    for vi, pairs in rows.items():
        for gi, w in pairs:
            groups[gi].add([int(vi)], w, "REPLACE")


def _remove_id(idb):
    if isinstance(idb, bpy.types.Object):
        bpy.data.objects.remove(idb, do_unlink=True)
    elif isinstance(idb, bpy.types.Mesh):
        bpy.data.meshes.remove(idb)
    elif isinstance(idb, bpy.types.Armature):
        bpy.data.armatures.remove(idb)
    elif isinstance(idb, bpy.types.Image):
        bpy.data.images.remove(idb)
    elif isinstance(idb, bpy.types.Material):
        bpy.data.materials.remove(idb)
    elif isinstance(idb, bpy.types.Collection):
        bpy.data.collections.remove(idb)


def _restore_modifiers(obj, stack):
    want = [st["key"] for st in stack]
    for m in list(obj.modifiers):
        if _mod_key(m) not in want:
            obj.modifiers.remove(m)
    have = {_mod_key(m): m for m in obj.modifiers}
    for st in stack:
        m = have.get(st["key"])
        if m is None:
            m = obj.modifiers.new(st["name"], st["type"])
            have[st["key"]] = m
        _apply_mod_state(m, st)
    order = [have[k].name for k in want]
    if [m.name for m in obj.modifiers] != order:
        if hasattr(obj.modifiers, "move"):
            for i, n in enumerate(order):
                cur = [m.name for m in obj.modifiers].index(n)
                if cur != i:
                    obj.modifiers.move(cur, i)
        else:  # no move API: rebuild in order
            for m in list(obj.modifiers):
                obj.modifiers.remove(m)
            for st in stack:
                _apply_mod_state(obj.modifiers.new(st["name"], st["type"]), st)


def mods_json(stack):
    """Modifier backup (from Transaction._mod_backups) as JSON-safe data (IDs by type and name)."""
    from .protect import jsonable
    return [dict(st, props={k: jsonable(v) for k, v in st["props"].items()},
                 idprops={k: jsonable(v) for k, v in st["idprops"].items()}) for st in stack]


_ID_COLL = {"Object": "objects", "Collection": "collections", "Image": "images", "Material": "materials",
            "Mesh": "meshes", "Texture": "textures", "Curve": "curves"}


def _unjson(v):
    if isinstance(v, dict) and "__id__" in v:
        kind, name = v["__id__"]
        coll = getattr(bpy.data, _ID_COLL.get(kind, ""), None) or bpy.data.node_groups
        return coll.get(name)
    if isinstance(v, list):
        return tuple(_unjson(x) for x in v)
    return v


def restore_modifiers_json(obj, stack):
    _restore_modifiers(obj, [dict(st, props={k: _unjson(v) for k, v in st["props"].items()},
                                  idprops={k: _unjson(v) for k, v in st["idprops"].items()}) for st in stack])


def begin(asset, step_key, history=False):
    """with txn.begin(asset, 'unwrap') as t: ... (commit on success, rollback + TxnFailed on error)."""
    return Transaction(asset, step_key, history=history)
