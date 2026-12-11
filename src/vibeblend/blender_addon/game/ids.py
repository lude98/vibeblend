"""Stable IDs for objects and collections: a custom property that survives renames; copies get a new one."""
import uuid

import bpy

PROP = "vb_uid"
KINDS = ("objects", "collections")


def uid(idb, create=True):
    """The ID's 12-hex uid (created on first use unless create=False)."""
    v = idb.get(PROP)
    if v or not create:
        return v or None
    v = uuid.uuid4().hex[:12]
    idb[PROP] = v
    return v


def find(u, kind="objects"):
    """ID with this uid in bpy.data.<kind>, or None."""
    if not u:
        return None
    for idb in getattr(bpy.data, kind):
        if idb.get(PROP) == u:
            return idb
    return None


def repair_duplicates(known=None):
    """Give copies (Shift+D copies custom properties) a fresh uid. Returns the number of IDs changed.

    known: {uid: name} last seen (ledger); the holder with that name keeps the uid, else the alphabetically first name
    ('Body' before 'Body.001'), so the original keeps its identity."""
    known = known or {}
    changed = 0
    for kind in KINDS:
        groups = {}
        for idb in getattr(bpy.data, kind):
            v = idb.get(PROP)
            if v and idb.library is None:
                groups.setdefault(v, []).append(idb)
        for v, ids in groups.items():
            if len(ids) < 2:
                continue
            keep = next((i for i in ids if i.name == known.get(v)), None) or min(ids, key=lambda i: (len(i.name), i.name))
            for i in ids:
                if i is not keep:
                    i[PROP] = uuid.uuid4().hex[:12]
                    changed += 1
    return changed
