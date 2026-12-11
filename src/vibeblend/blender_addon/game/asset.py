"""Asset model: '#Name' collection, 'Name' root object (children included) or an object list.

Config (JSON custom property vb_asset on the holder): schema version + explicitly set parameters.
Generated data lives in VB_Generated/<Name>.game of the asset's scene, outside the source."""
import difflib
import json
import re

import bpy

from . import ids, ledger, profile

PROP = "vb_asset"
SCHEMA = 1
GEN_PROP = "vb_gen"
_COLLISION = re.compile(r"^(UCX|UBX|USP|UCP)_(.+?)(?:_\d+)?(?:\.\d+)?$")
# Godot style: <part or export mesh>-col / -colonly / -convcolonly (also _NN or .001 after it)
_GODOT_COL = re.compile(r"^(.+?)-(col|colonly|convcolonly)(?:_\d+)?(?:\.\d+)?$")
_SUFFIX = re.compile(r"^(.+?)_(low|high|cage)(?:_([A-Za-z0-9]+))?(?:\.\d+)?$")  # <Part>_high_<x>: a floater
_LOD = re.compile(r"^(.+?)_LOD(\d+)$")  # <export mesh>_LOD1...: an authored LOD level (never a part)


def _pair_kind(name):
    """'high' | 'cage' for names that are bake sources (never parts), else None."""
    m = _SUFFIX.match(name)
    return m.group(2) if m and m.group(2) in ("high", "cage") else None


class AssetError(ValueError):
    pass


def _is_convention(o):
    return (bool(_COLLISION.match(o.name)) or bool(_GODOT_COL.match(o.name)) or o.name.startswith("SOCKET_")
            or bool(_LOD.match(o.name)))


def _registered_holders(scene):
    out = [c for c in bpy.data.collections if PROP in c and _in_scene(c, scene)]
    out += [o for o in scene.objects if PROP in o]
    return out


def _in_scene(coll, scene):
    return coll == scene.collection or coll in scene.collection.children_recursive


def _inputs(holder):
    """Names of the nested assets the holder takes in as inputs (config 'inputs': ['#Bolts', 'BoltRoot'])."""
    try:
        v = json.loads(holder.get(PROP) or "{}").get("inputs") or []
    except ValueError:
        return set()
    return {str(x).lstrip("#") for x in (v if isinstance(v, (list, tuple)) else [v])}


def nested(holder):
    """Assets nested in holder: sub-collections or child objects (at any depth) with their own config."""
    if isinstance(holder, bpy.types.Collection):
        return [c for c in holder.children_recursive if PROP in c]
    return [o for o in holder.children_recursive if PROP in o]


def _objects_of(holder, scene):
    """Objects of a holder, without nested assets (sub-collections or child roots that carry their own config),
    except the ones its config takes in as inputs."""
    ins = _inputs(holder)
    if isinstance(holder, bpy.types.Collection):
        objs, stack = [], [holder]
        while stack:
            c = stack.pop()
            objs += [o for o in c.objects if o not in objs]
            stack += [ch for ch in c.children if PROP not in ch or ch.name in ins]
        return [o for o in objs if not o.get(GEN_PROP)]
    try:
        members = json.loads(holder.get(PROP) or "{}").get("members")
    except ValueError:
        members = None
    if members is not None:  # an object-list asset: its members are stored with the config
        return [o for o in (ids.find(u) for u in members) if o is not None and not o.get(GEN_PROP)]
    out, stack = [], [holder]
    while stack:
        o = stack.pop()
        if o is not holder and PROP in o and o.name not in ins:
            continue
        out.append(o)
        stack += list(o.children)
    return [o for o in out if not o.get(GEN_PROP)]


class Asset:
    def __init__(self, holder, objects=None, scene=None):
        self.holder = holder
        self.scene = scene or bpy.context.scene
        self._objects = objects

    # identity -----------------------------------------------------------
    @property
    def name(self):
        return self.holder.name

    @property
    def uid(self):
        return ids.uid(self.holder)

    @property
    def objects(self):
        objs = self._objects if self._objects is not None else _objects_of(self.holder, self.scene)
        if self._objects is None and isinstance(self.holder, bpy.types.Object) and self.holder.type != "MESH":
            objs = [o for o in objs if o is not self.holder] + [self.holder]
        return objs

    @property
    def parts(self):
        """Source meshes (not collision/socket conventions, not _high/_cage/floaters, not objects named in the
        pairs config, not generated), sorted by name."""
        named = self._pair_names()
        return sorted((o for o in self.objects if o.type == "MESH" and not _is_convention(o)
                       and not _pair_kind(o.name) and o.name not in named),
                      key=lambda o: o.name)

    @property
    def helpers(self):
        """Bake sources that are not parts: highs, floaters and cages (by name or the pairs config). Only the
        steps that read them (highpoly, bake) hash them; the asset-wide arrangement leaves them out."""
        named = self._pair_names()
        return [o for o in self.objects if o.type == "MESH" and (_pair_kind(o.name) or o.name in named)]

    def _pair_names(self):
        try:
            pairs = json.loads(self.holder.get(PROP) or "{}").get("pairs") or {}
        except ValueError:
            return set()
        out = set()
        for spec in pairs.values():
            for v in (spec or {}).values():
                out.update([v] if isinstance(v, str) else (v or []))
        return out

    @staticmethod
    def part_name(o):
        m = _SUFFIX.match(o.name)
        return m.group(1) if m and m.group(2) == "low" and m.group(3) is None else o.name

    # config -------------------------------------------------------------
    def _raw(self):
        try:
            return json.loads(self.holder.get(PROP) or "{}")
        except ValueError:
            return {}

    @property
    def explicit(self):
        d = self._raw()
        d.pop("schema", None)
        return d

    @property
    def config(self):
        return profile.resolve(self.explicit, self.scene)

    def set(self, **cfg):
        ids.uid(self.holder)  # identity exists from the first declaration (survives undo of later steps)
        d = self._raw()
        d.update(cfg)
        if self._objects is not None:  # object list: other assets must see the members (shared-object conflicts)
            d["members"] = [ids.uid(o) for o in self._objects]
        d["schema"] = SCHEMA
        self.holder[PROP] = json.dumps(d, sort_keys=True)
        return self

    def register(self):
        if PROP not in self.holder:
            self.set()
        return self

    @property
    def kind(self):
        """'prop' (static, default) or 'jointed' (rigid parts on bones)."""
        k = self.config.get("kind", "prop")
        return k if isinstance(k, str) else "prop"

    @property
    def prefix(self):
        """Export mesh name prefix: SK_ for a skeletal mesh, SM_ for a static one."""
        return "SK_" if self.kind == "jointed" else "SM_"

    # structure ----------------------------------------------------------
    def meshes(self):
        """{export mesh name: [part objects]} from the merge rule ('all' | 'none' | 'material' | 'collection' |
        {mesh: [part names]}). 'material': one mesh per main slot material (most faces) of the parts,
        'collection': one per sub-collection; both split by rigid group where a key spans several."""
        rule = self.config.get("merge", "all")
        parts = self.parts
        if rule == "none":
            return {f"{self.prefix}{self.part_name(p)}": [p] for p in parts}
        if rule in ("material", "collection"):
            return self._meshes_by(parts, _main_material if rule == "material" else self._sub_collection)
        if isinstance(rule, dict):
            by_name = {self.part_name(p): p for p in parts}
            out = {m: [by_name[n] for n in names if n in by_name] for m, names in rule.items()}
            rest = [p for p in parts if not any(p in v for v in out.values())]
            if rest:
                out.setdefault(f"{self.prefix}{self.name}", []).extend(rest)
            return out
        return {f"{self.prefix}{self.name}": parts}

    def _meshes_by(self, parts, key_of):
        groups = self.config.get("rigid_groups") or {}
        group_of = {n: g for g, ms in groups.items() for n in ms}
        keyed = {}
        for p in parts:
            keyed.setdefault(key_of(p), []).append(p)
        out = {}
        for k in sorted(keyed, key=lambda k: (k is not None, k or "")):
            ps = keyed[k]
            base = f"{self.prefix}{self.name}" + (f"_{_name_part(k, self.name)}" if k is not None else "")
            by_group = {}
            for p in ps:
                by_group.setdefault(group_of.get(self.part_name(p)), []).append(p)
            split = len(by_group) > 1  # an export mesh holds one rigid group only (spec 12)
            for g in sorted(by_group, key=lambda g: (g is not None, g or "")):
                name = base + (f"_{_name_part(g, self.name)}" if split and g is not None else "")
                n, i = name, 2
                while n in out:
                    n, i = f"{name}_{i}", i + 1
                out[n] = by_group[g]
        return out

    def _sub_collection(self, part):
        """The collection holding the part below the asset (None: directly in the asset's own collection)."""
        if isinstance(self.holder, bpy.types.Collection):
            inside = [c for c in self.holder.children_recursive if PROP not in c]
            cols = sorted((c for c in part.users_collection if c in inside), key=lambda c: c.name)
            return cols[0].name if cols else None
        own = {c.name for c in self.holder.users_collection}
        cols = sorted(c.name for c in part.users_collection if c.name not in own)
        return cols[0] if cols else None

    def mesh_of(self, part):
        return next((m for m, ps in self.meshes().items() if part in ps), None)

    @property
    def authored(self):
        """Hand-made inputs found by naming convention: collision, sockets, high/low/cage per part uid."""
        out = {"collision": {}, "sockets": {}, "lods": {}, "high": {}, "low": {}, "cage": {}, "floaters": {},
               "orphans": []}
        objs = sorted(self.objects, key=lambda o: o.name)  # deterministic: the first _high is the main one
        pairs = self.explicit.get("pairs") or {}
        named = self._pair_names()
        by_part = {self.part_name(p): p for p in self.parts}
        part_set = set(self.parts)
        for o in objs:
            m = _COLLISION.match(o.name)
            if m:
                out["collision"].setdefault(m.group(2), []).append(o)
                continue
            m = _GODOT_COL.match(o.name)
            if m:  # named after a part: its export mesh; else an export mesh name (plan reports unknown ones)
                owner = by_part.get(m.group(1))
                out["collision"].setdefault((self.mesh_of(owner) if owner is not None else None) or m.group(1),
                                            []).append(o)
                continue
            m = _LOD.match(o.name)
            if m and o.type == "MESH":
                out["lods"].setdefault(m.group(1), {})[int(m.group(2))] = o
                continue
            if o.name.startswith("SOCKET_"):
                p = o.parent
                while p is not None and p not in part_set:
                    p = p.parent
                mesh = self.mesh_of(p) if p is not None else None
                out["sockets"].setdefault(mesh or f"{self.prefix}{self.name}", []).append(o)
                continue
            if o.name in named:
                continue  # explicit pairs below
            m = _SUFFIX.match(o.name)
            if not m:
                continue
            base, kind, extra = m.groups()
            if kind == "low":
                if extra is None and base in by_part:
                    out["low"][ids.uid(by_part[base])] = o
                continue
            if base not in by_part:
                out["orphans"].append((o.name, f"no part {base!r} for _{kind}{_suggest(base, list(by_part))}"))
                continue
            u = ids.uid(by_part[base])
            if kind == "high" and (extra is not None or u in out["high"]):
                out["floaters"].setdefault(u, []).append(o)
            elif kind == "cage" and (extra is not None or u in out["cage"]):
                out["orphans"].append((o.name, f"{base} has a cage already ({out['cage'][u].name})"
                                       if u in out["cage"] else "only one cage per part (no _cage_<x>)"))
            else:
                out[kind][u] = o
        for pname, spec in pairs.items():
            if pname not in by_part:
                out["orphans"].append((pname, f"pairs: no part {pname!r}{_suggest(pname, list(by_part))}"))
                continue
            u = ids.uid(by_part[pname])
            spec = spec or {}
            for kind in ("high", "cage"):
                if spec.get(kind):
                    o = bpy.data.objects.get(spec[kind])
                    if o is None:
                        out["orphans"].append((spec[kind], f"pairs {pname}.{kind}: no object {spec[kind]!r}"))
                    else:
                        out[kind][u] = o
            if spec.get("floaters") is not None:
                fl = [bpy.data.objects.get(n) for n in spec["floaters"]]
                for n, o in zip(spec["floaters"], fl):
                    if o is None:
                        out["orphans"].append((n, f"pairs {pname}.floaters: no object {n!r}"))
                out["floaters"][u] = [o for o in fl if o is not None]
        return out

    @property
    def conflicts(self):
        """Names of this asset's objects that also belong to another registered asset (an asset taken in as an
        input shares its objects with the one that takes it in: no conflict)."""
        mine = set(self.objects)
        shared = set()
        ins = _inputs(self.holder)
        for h in _registered_holders(self.scene):
            if h == self.holder or h.name in ins or self.holder.name in _inputs(h):
                continue
            shared |= mine & set(_objects_of(h, self.scene))
        return sorted(o.name for o in shared)

    # generated data -----------------------------------------------------
    def _gen_root(self, create):
        for c in self.scene.collection.children:
            if c.get("vb_gen_root"):
                return c
        if not create:
            return None
        c = bpy.data.collections.new("VB_Generated")
        c["vb_gen_root"] = True
        c[GEN_PROP] = True
        self.scene.collection.children.link(c)
        return c

    def gen_collection(self, create=True):
        """VB_Generated/<Name>.game of this asset (follows renames through the asset uid)."""
        root = self._gen_root(create)
        if root is None:
            return None
        for c in root.children:
            if c.get("vb_asset_uid") == self.uid:
                if c.name != f"{self.name}.game":
                    c.name = f"{self.name}.game"
                return c
        if not create:
            return None
        c = bpy.data.collections.new(f"{self.name}.game")
        c["vb_asset_uid"] = self.uid
        c[GEN_PROP] = True
        root.children.link(c)
        return c

    def staging_collection(self):
        """Hidden VB_Generated/.staging collection (excluded from the view layer) for shadow builds."""
        root = self._gen_root(True)
        for c in root.children:
            if c.get("vb_staging"):
                return c
        c = bpy.data.collections.new(".staging")
        c["vb_staging"] = True
        c[GEN_PROP] = True
        root.children.link(c)
        for vl in self.scene.view_layers:
            lc = _find_layer_coll(vl.layer_collection, c)
            if lc:
                lc.exclude = True
        return c

    def link_generated(self, obj, working=True):
        """Put obj into <Name>.game; working meshes are hidden in the viewport and in renders."""
        g = self.gen_collection()
        for c in list(obj.users_collection):
            if c != g:
                c.objects.unlink(obj)
        if obj.name not in g.objects:
            g.objects.link(obj)
        obj[GEN_PROP] = True
        obj["vb_gen_of"] = self.name
        obj["vb_working"] = bool(working)
        obj.hide_render = bool(working)
        for vl in self.scene.view_layers:
            try:
                obj.hide_set(bool(working), view_layer=vl)
            except RuntimeError:
                pass
        return obj

    def generated(self):
        g = self.gen_collection(create=False)
        return list(g.objects) if g else []


def _find_layer_coll(lc, coll):
    if lc.collection == coll:
        return lc
    for ch in lc.children:
        r = _find_layer_coll(ch, coll)
        if r:
            return r
    return None


MERGE_MODES = ("all", "none", "material", "collection")
EXPORT_PREFIXES = ("SM_", "SK_")  # static / skeletal export mesh names


def _main_material(part):
    """Name of the slot material on most faces of the part (None: no material)."""
    slots = [s.material for s in part.material_slots]
    if not any(slots):
        return None
    if len(slots) > 1 and len(part.data.polygons):
        import numpy as np
        idx = np.zeros(len(part.data.polygons), dtype=np.int32)
        part.data.polygons.foreach_get("material_index", idx)
        counts = np.bincount(np.clip(idx, 0, len(slots) - 1), minlength=len(slots))
        order = sorted(range(len(slots)), key=lambda i: (-int(counts[i]), i))
    else:
        order = range(len(slots))
    return next((slots[i].name for i in order if slots[i] is not None), None)


def _name_part(text, asset_name):
    """A key as part of a mesh name: letters, digits and _ only, without a leading '<asset>_'."""
    s = re.sub(r"[^0-9A-Za-z_]+", "_", str(text)).strip("_") or "x"
    pre = asset_name + "_"
    return s[len(pre):] if s.startswith(pre) and len(s) > len(pre) else s


# config keys besides the profile's (profile.DEFAULTS, CAMERA_KEYS) and the steps' params (also settable here)
STRUCT_KEYS = ("rigid_groups", "merge", "pivots", "texsets", "part_workflows", "pairs", "step_params", "members",
               "camera_object", "tris_budget", "inputs", "joints")


def bad_inputs(a):
    """'' or why the asset's inputs are wrong: each must name an asset nested in it ('#Sub' or 'SubRoot')."""
    names = sorted(h.name for h in nested(a.holder))
    for n in sorted(_inputs(a.holder)):
        if n not in names:
            return (f"inputs: {n!r} is no asset nested in {a.name}"
                    + (_suggest(n, names) if names else " (nested assets: none)"))
    return ""


def config_keys():
    from . import step
    return (set(profile.DEFAULTS) | set(profile.CAMERA_KEYS) | set(STRUCT_KEYS)
            | {k for c in step.REGISTRY.values() if not c.name.startswith("_") for k in c.params})


def unknown_config(cfg):
    """(known part of cfg, refusal text or ''): unknown keys are not stored (a typo would change nothing)."""
    known = config_keys()
    bad = sorted(k for k in cfg if k not in known)
    if not bad:
        return cfg, ""
    return ({k: v for k, v in cfg.items() if k in known},
            f"unknown key{'s' if len(bad) > 1 else ''} {', '.join(repr(k) for k in bad)}"
            + _suggest(bad[0], sorted(known)) + " not set")


def _suggest(name, pool):
    near = difflib.get_close_matches(name, pool, n=3, cutoff=0.5)
    return f" (did you mean: {', '.join(near)})" if near else ""


def resolve(target, scene=None):
    """Asset for '#Collection', 'RootObject', an Object/Collection or a list of objects. Repairs duplicate uids."""
    scene = scene or bpy.context.scene
    ids.repair_duplicates(ledger.current().names)
    if isinstance(target, Asset):
        return target
    if isinstance(target, bpy.types.Collection):
        return Asset(target, scene=scene)
    if isinstance(target, bpy.types.Object):
        return Asset(target, scene=scene)
    if isinstance(target, (list, tuple)):
        objs = [bpy.data.objects[o] if isinstance(o, str) else o for o in target]
        if not objs:
            raise AssetError("empty object list")
        return Asset(objs[0], objects=objs, scene=scene)
    if isinstance(target, str) and target.startswith("#"):
        c = bpy.data.collections.get(target[1:])
        if c is None or c.get(GEN_PROP):
            raise AssetError(f"no collection {target[1:]!r}{_suggest(target[1:], [c.name for c in bpy.data.collections if not c.get(GEN_PROP)])}")
        return Asset(c, scene=scene)
    if isinstance(target, str):
        o = bpy.data.objects.get(target)
        if o is None:
            c = bpy.data.collections.get(target)
            hint = f" (collection: use '#{target}')" if c else _suggest(target, [o.name for o in bpy.data.objects])
            raise AssetError(f"no object {target!r}{hint}")
        return Asset(o, scene=scene)
    raise AssetError(f"cannot use {type(target).__name__} as an asset")
