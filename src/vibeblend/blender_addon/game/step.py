"""Step framework: every pipeline step is individually runnable, verifiable and repeatable.

step.run(name, target, force=None, dry_run=False, **params) -> one line '<step> <Asset>: <summary>'.
Runner: resolve asset -> conflicts -> upstream done? -> adopt hand-edited parameters of own modifiers -> protect edited
outputs -> input key unchanged? -> shadow build in a transaction -> verify (error = rollback) -> stamp provenance ->
ledger + history. Parameters given in a call are saved as explicit (except one-shot keys) after a successful run."""
import json
import time
import uuid
from collections import namedtuple

import bpy

from .. import guard
from . import asset as _asset
from . import facets, ids, ledger, profile, protect, txn

REGISTRY = {}
SATISFIED = ("done", "locked", "frozen")  # upstream states a step may build on (adopted outputs count as done)
ONE_SHOT = {"force", "dry_run", "paint", "uv", "budget_s", "engine", "out", "faults", "fake"}
HISTORY = 8  # runs kept per asset for vb.rollback
BG_OPEN = "bg_open"  # ledger: asset[BG_OPEN][step] = what a background step's run (bake, texture) started from

Finding = namedtuple("Finding", "id severity where text fix action", defaults=(None,))
# a correction as a parameter change (spec 16): step name or "asset" (asset config); a dict value merges key-wise
Action = namedtuple("Action", "step param value")


class Step:
    name = ""
    version = 1
    kind = "generate"      # 'generate' | 'authored'
    params = {}            # defaults
    reads = ()             # facets of the source: geometry, shape, uv, modifiers, arrangement, materials, config
    writes = ()            # 'modifiers' -> modifier stacks of all parts are backed up for rollback
    after = ()             # upstream steps that must be done
    asset_kinds = ()       # non-empty: the step applies only to assets of these kinds (rig: jointed)
    creates = False        # True: the step creates its output objects; outputs it no longer produces are retired
    pipeline = False       # listed in vb.status even before it ran
    adoptable = False      # True: run() keeps adopted outputs (ctx.is_adopted); vb.adopt marks only these steps
    order = 100

    def keys(self, asset):
        return [self.name]

    def applies(self, asset):
        """False: the step has nothing to do for this asset (vb.status leaves it out until it ran)."""
        return True

    def requires(self, asset):
        """Upstream steps that must be done and whose output digests feed the input key: `after`, plus steps that
        apply only to some assets (merge reads texture when materials are set)."""
        return self.after

    def input_key(self, ctx):
        return default_input_key(ctx)

    def run(self, ctx):
        raise NotImplementedError

    def verify(self, ctx):
        return []

    def after_commit(self, ctx):
        """After a successful commit, before stamping (e.g. wire materials to the images the commit created)."""

    def on_edited(self, ctx, names):
        """Outputs names are edited and protected: secure what can be kept; -> a way to keep it ('...; ') or ''."""
        return ""

    def undo_files(self, restore):
        """vb.rollback of a run that set ctx.restore: write back what it changed outside Blender."""


def register(cls):
    REGISTRY[cls.name] = cls
    return cls


class Context:
    def __init__(self, asset, step, key, params, per_obj, rec, force=None, call=None):
        self.asset, self.step, self.key = asset, step, key
        self.call = call or {}  # this call's arguments, including one-shot releases such as paint='transfer'
        self.params, self.per_obj, self.rec, self.force = params, per_obj, rec or {}, force
        self.ledger = ledger.current()
        self.txn = None
        self.outputs = {}   # final_name -> facets to stamp
        self.mods = {}      # obj uid -> {modkey: params}
        self.data = {}      # step-specific record data (e.g. the plan)
        self.findings = []  # problems found while running (checked with verify())
        self.uncaptured = []  # inputs the input key holds without their content (a missing image file)
        self.asset_set = {}  # asset ledger entries to replace at commit (paint layers); vb.rollback restores them
        self.restore = None  # what vb.rollback writes back outside Blender (export: the replaced files), by undo_files
        self.adopted = {}   # final_name -> input key at adoption: outputs authored by hand, kept by the step

    def is_adopted(self, final_name):
        return final_name in self.adopted

    def params_for(self, obj):
        d = dict(self.params)
        d.update(self.per_obj.get(ids.uid(obj), {}))
        return d

    def own_modifier(self, obj, name, kind):
        """The modifier this step put on obj earlier (kept in place, so hand edits and persistent_uid survive),
        else a new one."""
        for k in protect.own_modifiers(obj, self.key):
            m = protect.find_modifier(obj, k)
            if m is not None and m.type == kind:
                return m
        return obj.modifiers.new(name, kind)

    def mark(self, obj, mod, names):
        params = {n: protect.jsonable(getattr(mod, n)) for n in names}
        protect.mark_modifier(obj, mod, self.key, params)
        self.mods.setdefault(ids.uid(obj), {})[facets.mod_key(mod)] = params

    def output(self, final_name, which=("geometry",)):
        self.outputs[final_name] = tuple(which)

    def previous(self, final_name):
        """The published output final_name of this step (None on the first run or if it is not ours)."""
        info = self.rec.get("outputs", {}).get(final_name)
        if info:
            return ids.find(info["uid"])
        o = bpy.data.objects.get(final_name)
        if o is not None and o.get(_asset.GEN_PROP) and o in self.asset.generated():
            return o
        return None

    def upstream(self, step_name, key=None):
        return self.ledger.step(self.asset.uid, key or step_name)


def _explicit_params(a, name):
    sp = a.explicit.get("step_params", {}).get(name, {})
    return dict(sp.get("*", {})), {k: v for k, v in sp.items() if k != "*"}


def resolve_params(st, a, call=None):
    cfg = a.config
    params = {k: cfg.get(k, v) for k, v in st.params.items()}
    common, per_obj = _explicit_params(a, st.name)
    params.update(common)
    params.update({k: v for k, v in (call or {}).items() if k in st.params or k not in ONE_SHOT})
    return params, per_obj


def default_input_key(ctx):
    st, a = ctx.step, ctx.asset
    parts = sorted(a.parts, key=ids.uid)
    pieces = [st.name, st.version, "%d.%d" % tuple(bpy.app.version[:2]),
              json.dumps(ctx.params, sort_keys=True, default=str), json.dumps(ctx.per_obj, sort_keys=True, default=str)]
    for f in st.reads:
        if f == "geometry":
            pieces += [ids.uid(p) + facets.geometry(p.data) for p in parts]
        elif f == "shape":  # geometry without UV seams
            pieces += [ids.uid(p) + facets.geometry(p.data, seams=False) for p in parts]
        elif f == "uv":
            pieces += [facets.uv_layout(p.data) for p in parts]
        elif f == "modifiers":
            pieces += [facets.modifiers(p, exclude=set(protect.own_modifiers(p, ctx.key))) for p in parts]
        elif f == "arrangement":  # highs, floaters and cages count only where they are read (highpoly, bake)
            helpers = set(a.helpers)
            pieces.append(facets.arrangement([o for o in a.objects if o not in helpers]))
        elif f == "materials":
            pieces += [facets.material(s.material) for p in parts for s in p.material_slots if s.material]
        elif f == "config":
            pieces.append(json.dumps(profile.key_config(a.config), sort_keys=True, default=str))
    pieces += list(upstream_digests(a, st, ctx.ledger).values())
    return facets.combine(*pieces)


def upstream_digests(a, st, L=None):
    """{upstream key: output digest} as the input key reads them (kept with each run: the status names the upstream
    steps that changed)."""
    L = L or ledger.current()
    out = {}
    for up in st.requires(a):
        cls = REGISTRY.get(up)
        for k in (cls().keys(a) if cls else [up]):
            out[k] = (L.step(a.uid, k) or {}).get("output_digest", "-")
    return out


def flush():
    """Evaluate pending depsgraph updates now, so they are attributed to whoever made them."""
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass


def _forced(force, name, kind):
    return (isinstance(force, (list, tuple, set)) and name in force) or (force is True and kind == "ai")


def _adopt(ctx):
    """Hand-edited parameters of this step's modifiers become explicit per-object parameters."""
    adopted = []
    for obj_uid, mods in ctx.rec.get("mods", {}).items():
        obj = ids.find(obj_uid)
        if obj is None:
            continue
        for mk in mods:
            m = protect.find_modifier(obj, mk)
            if m is None:
                continue
            changed = protect.modifier_params_changed(obj, m)
            if changed:
                ctx.per_obj.setdefault(obj_uid, {}).update(changed)
                adopted.append(f"{obj.name}.{m.name}")
    if adopted:
        sp = dict(ctx.asset.explicit.get("step_params", {}))
        mine = dict(sp.get(ctx.step.name, {}))
        for k, v in ctx.per_obj.items():
            mine[k] = v
        sp[ctx.step.name] = mine
        ctx.asset.set(step_params=sp)
    return adopted


def stamped_outputs(a, key):
    """{name: {'uid'}} of the asset's generated objects stamped by step key. They stand in for the outputs of a record
    the ledger lost (a .blend copied without its .vibeblend folder): the stamps in the file keep hand edits
    protected."""
    return {o.name: {"uid": ids.uid(o)} for o in a.generated() if key in protect.provenance(o)}


def _blocked(ctx, outputs=None):
    """Outputs (or own modifiers) changed outside this step that the caller did not release with force."""
    out = []
    rec = ctx.rec or {}
    for final, info in (rec.get("outputs", {}) if outputs is None else outputs).items():
        s = protect.state(ids.find(info["uid"]), ctx.key)
        if s.startswith("edited_"):
            kind = s[7:]
            if not _forced(ctx.force, final, kind):
                out.append((final, kind))
    for obj_uid, mods in rec.get("mods", {}).items():
        obj = ids.find(obj_uid)
        if obj is None:
            continue
        for mk in mods:
            if protect.find_modifier(obj, mk) is None and not _forced(ctx.force, obj.name, "human"):
                out.append((obj.name, "human"))
    return out


def _missing(ctx):
    return any(ids.find(i["uid"]) is None for i in ctx.rec.get("outputs", {}).values())


def _retire_orphans(ctx, rec, t):
    """Outputs of the previous run that this run did not produce again (a renamed or removed part, a changed
    merge rule) go to history with the swap, instead of staying in the scene next to their successors."""
    swapped = {id(old) for old, _new, _final, _w in t._swaps if old is not None}
    for final, info in (rec or {}).get("outputs", {}).items():
        if final in ctx.outputs:
            continue
        o = ids.find(info["uid"])
        if o is not None and id(o) not in swapped and o in ctx.asset.generated():
            t.retire(o)


def _guard_replacements(ctx, t):
    """No swap or retirement may drop edits that other steps' stamps on the old object show (hand-moved islands on
    a bake mesh freeze replaces): hand edits need force=[name] (or adopt / uv='transfer'), AI edits force=True."""
    named = set(ctx.force) if isinstance(ctx.force, (list, tuple, set)) else set()
    olds = [old for old, _new, _final, _w in t._swaps if old is not None] + list(t._retired)
    for old in olds:
        by = adopted_by(ctx.asset, old, skip=ctx.key)
        if by and old.name not in named and old.name not in ctx.data.get("uv_transfer", ()):
            ways = (["uv='transfer' carries its UVs over"] if ctx.step.name == "freeze" else []) + [
                f"force=['{old.name}'] replaces it"]
            raise txn.TxnFailed(f"conflict: {old.name} is adopted by {', '.join(by)} (authored by hand); "
                                + ", ".join(ways))
        for key, e in sorted(protect.provenance(old).items()):
            if key == ctx.key:
                continue
            now = protect.fingerprint(old, e["fp"].keys())
            changed = [f for f in sorted(e["fp"]) if now.get(f) != e["fp"][f]]
            if not changed or old.name in named:
                continue
            if changed == ["uv"] and old.name in ctx.data.get("uv_transfer", ()):
                continue  # uv='transfer' carried them onto the successor
            what = ", ".join(changed)
            if protect.who(old) == "human":
                ways = (["uv='transfer' carries them over"] if changed == ["uv"] else []) + [
                    f"adopt('{old.name}') keeps the mesh", f"force=['{old.name}'] replaces it"]
                raise txn.TxnFailed(f"conflict: {old.name} has hand-edited {what} ({key}); " + ", ".join(ways))
            if ctx.force is not True:
                raise txn.TxnFailed(f"conflict: {old.name} has {what} edited by AI code ({key}); force=True replaces it")


def _stamped(o, key, rec):
    """o still is the object rec's run produced (a step that replaced it leaves a successor without the stamp)."""
    return o is not None and protect.provenance(o).get(key, {}).get("run") == (rec or {}).get("run")


def adopted_by(a, o, skip=None):
    """Step keys of asset a whose record keeps o as authored (adopted there, and o is still the object stamped)."""
    uid, out = ids.uid(o, create=False), []
    for key, rec in (ledger.current().asset(a.uid).get("steps") or {}).items():
        if key != skip and any(i.get("uid") == uid and "adopted" in i for i in (rec.get("outputs") or {}).values()) \
                and _stamped(o, key, rec):
            out.append(key)
    return sorted(out)


def out_of_sync(key, rec):
    """The file holds the outputs (or modifier settings) of another run than the ledger records: undo, a crash
    or an older save. The ledger is written at once, the .blend file only on save."""
    for info in (rec or {}).get("outputs", {}).values():
        o = ids.find(info["uid"])
        if o is not None and protect.provenance(o).get(key, {}).get("run") != rec.get("run"):
            return True
    for obj_uid, mods in (rec or {}).get("mods", {}).items():
        o = ids.find(obj_uid)
        if o is None:
            continue
        marks = protect.modifier_marks(o)
        for mk, params in mods.items():
            e = marks.get(mk)
            if e is None or e.get("step") != key:
                return True
            if any(not protect.same(e["params"].get(k), v) for k, v in params.items()):
                return True
    return False


def _persist_call_params(a, st, call):
    keep = {k: v for k, v in (call or {}).items() if k not in ONE_SHOT}
    if not keep:
        return
    sp = dict(a.explicit.get("step_params", {}))
    mine = dict(sp.get(st.name, {}))
    common = dict(mine.get("*", {}))
    common.update(keep)
    mine["*"] = common
    sp[st.name] = mine
    a.set(step_params=sp)


def _run_key(st, a, key, force, dry_run, call):
    L = ledger.current()
    rec = L.step(a.uid, key)
    from . import status
    for up in st.requires(a):
        s = status.state(a, up)
        if s not in SATISFIED:
            return f"needs {up} ({s})" + ("; vb.finalize brings the pipeline up to date" if s == "stale" else "")
    params, per_obj = resolve_params(st, a, call)
    ctx = Context(a, st, key, params, per_obj, rec, force, call)
    adopted = _adopt(ctx) if rec else []
    lost = None if rec else stamped_outputs(a, key)  # no record, but outputs stamped by key in the file
    blocked = _blocked(ctx) if rec else _blocked(ctx, lost)
    if blocked:
        human = [n for n, k in blocked if k == "human"]
        ai = [n for n, k in blocked if k == "ai"]
        L.set_step(a.uid, key, dict(rec or {"outputs": lost}, state="edited"))
        kept = st.on_edited(ctx, [n for n, _k in blocked])
        if human:
            keep = ((f"adopt('{human[0]}') keeps it, " if len(human) == 1 else "adopt(name) keeps each, ")
                    if st.adoptable else "")
            return (f"edited by hand: {', '.join(human)} (protected); "
                    f"{kept}{keep}force={human!r} replaces {'it' if len(human) == 1 else 'them'}")
        return f"edited by AI code: {', '.join(ai)}; {kept}force=True replaces"
    facets.UNCAPTURED.clear()
    ikey = st.input_key(ctx)
    ctx.uncaptured = sorted(set(facets.UNCAPTURED))  # hashed without content: reported with the run
    named = set(force) if isinstance(force, (list, tuple, set)) else set()
    outs_rec = (rec or {}).get("outputs", {})
    ctx.adopted = {f: i["adopted"] for f, i in outs_rec.items()
                   if "adopted" in i and f not in named and _stamped(ids.find(i["uid"]), key, rec)}
    if ctx.adopted and len(ctx.adopted) == len(outs_rec) and not _missing(ctx):
        if rec.get("state") != "done":  # e.g. the conflict that led to adopt: nothing is left to build
            L.set_step(a.uid, key, {k: v for k, v in rec.items() if k != "error"} | {"state": "done"})
        changed = sorted(f for f, k in ctx.adopted.items() if k != ikey)
        if changed:  # every output is authored: nothing to build
            return f"frozen: adopted {', '.join(changed)} (inputs changed); force={changed!r} regenerates"
        return "unchanged"
    if (rec and rec.get("state") == "done" and rec.get("input_key") == ikey and not force and not adopted
            and not _missing(ctx) and not out_of_sync(key, rec)):
        return "unchanged" + untracked(ctx.uncaptured)  # a rerun sees no more of it: the state stays stale
    if dry_run:
        return "would run" + (" (adopts " + ", ".join(adopted) + ")" if adopted else "")
    run_id = uuid.uuid4().hex[:10]
    t0 = time.perf_counter()
    protect.runtime.in_step = True
    try:
        with txn.begin(a, key, history=True) as t:
            ctx.txn = t
            if "modifiers" in st.writes:
                for p in a.parts:
                    t.backup_modifiers(p)
            summary = st.run(ctx)
            if st.creates:
                _retire_orphans(ctx, rec, t)
            _guard_replacements(ctx, t)
            findings = list(ctx.findings) + list(st.verify(ctx) or [])
            errs = [f for f in findings if f.severity == "error"]
            conflicts = [f for f in errs if f.id.startswith("conflict")]
            if conflicts:
                raise txn.TxnFailed("; ".join(f.text for f in conflicts[:3]))
            if errs:
                raise txn.TxnFailed("verify: " + "; ".join(f"{f.where}: {f.text}" for f in errs[:3]))
        try:
            st.after_commit(ctx)
        except Exception as e:  # noqa: BLE001 - partial publish: record it, never a raw traceback
            L.set_step(a.uid, key, dict(rec or {}, state="failed", error=str(e)))
            return f"failed: {e}"
    except txn.TxnFailed as e:
        msg = str(e)
        conflict = msg.startswith("conflict")
        L.set_step(a.uid, key, dict(rec or {}, state="conflict" if conflict else "failed", error=msg))
        return msg if conflict else f"rolled back: {msg}"
    finally:
        flush()
        protect.runtime.in_step = False
    outs, inplace = {}, {}
    for final, which in ctx.outputs.items():
        o = bpy.data.objects.get(final)
        if o is None:
            continue
        if o not in t._new:  # changed in place (unwrap's UVs): rollback restores it instead of removing it
            inplace[ids.uid(o)] = protect.provenance(o).get(key)
        fps = protect.fingerprint(o, which)
        protect.stamp(o, key, run_id, fps)
        outs[final] = {"uid": ids.uid(o), "fp": fps}
    files = {k: v for k, v in t.result.items() if k not in outs and k not in ctx.outputs}
    prev_params = json.loads(json.dumps(a.explicit.get("step_params", {}).get(st.name)))
    _persist_call_params(a, st, call)
    ctx.params, ctx.per_obj = resolve_params(st, a)
    new_key = st.input_key(ctx)
    for final in outs:
        if final in ctx.adopted:  # None: adopted by this run (unwrap keeps transferred UVs): as of these inputs
            outs[final]["adopted"] = ctx.adopted[final] = ctx.adopted[final] or new_key
    new_rec = {"state": "done", "input_key": new_key, "params": ctx.params, "version": st.version,
               "outputs": outs, "files": files, "mods": ctx.mods, "run": run_id, "summary": summary,
               "data": ctx.data, "time": round(time.perf_counter() - t0, 3), "ups": upstream_digests(a, st, L),
               "output_digest": facets.combine(json.dumps(outs, sort_keys=True), json.dumps(files, sort_keys=True),
                                               json.dumps(ctx.data, sort_keys=True, default=str))}
    if "config" in st.reads:  # the config keys this run read: the status names the ones that change
        new_rec["cfg"] = json.loads(json.dumps(profile.key_config(a.config), default=str))
    L.set_step(a.uid, key, new_rec)
    prev_asset = {}
    for k, v in ctx.asset_set.items():
        prev_asset[k] = json.loads(json.dumps(L.asset(a.uid).get(k)))
        L.asset(a.uid)[k] = v
    hist = L.asset(a.uid).setdefault("history", [])
    entry = {"run": run_id, "key": key, "step": st.name, "prev": rec, "replaced": t.replaced,
             "mods": {ids.uid(o): txn.mods_json(stack) for o, (stack, _m) in t._mod_backups.items()},
             "marks": {ids.uid(o): m for o, (_s, m) in t._mod_backups.items()},
             "inplace": inplace, "uvs": _uv_history(L, t), "asset": prev_asset, "params": [prev_params]}
    weights = {ids.uid(o): [names, {str(v): [list(p) for p in pairs] for v, pairs in rows.items()}]
               for o, (names, rows) in t._weight_backups.items() if o not in t._new}
    if weights:  # vertex groups a run rewrote in place (skin): vb.rollback brings them back
        entry["weights"] = weights
    if ctx.restore:
        entry["restore"] = ctx.restore
    _tag(L.asset(a.uid), entry)
    hist.append(entry)
    trim_history(hist)
    warns = [f for f in findings if f.severity == "warn"]
    if warns:
        summary += " | warn: " + "; ".join(f.text for f in warns[:2])
    summary += untracked(ctx.uncaptured)
    if adopted:
        summary += " | adopted " + ", ".join(adopted)
    frozen = sorted(f for f, k in ctx.adopted.items() if f in outs and k != new_rec["input_key"])
    if frozen:
        summary += f" | frozen: adopted {', '.join(frozen)} (inputs changed); force={frozen!r} regenerates"
    return summary


def untracked(items):
    """' | untracked input: ...' for inputs hashed without their content (a missing image file), else ''."""
    if not items:
        return ""
    return (" | untracked input: " + "; ".join(items[:2]) + (f" (+{len(items) - 2})" if len(items) > 2 else "")
            + ": changes to it are not seen, the step stays stale")


def _tag(rec, entry):
    """Tag a history entry with the open atomic finalize run or qa fix round it belongs to."""
    fin = rec.get("finalize") or {}
    if fin.get("atomic"):  # part of an open atomic finalize run: kept until the run is released or discarded
        entry["atomic"] = fin["id"]
    fx = (rec.get("qa") or {}).get("fix") or {}
    if fx.get("tag") and fx.get("phase") == "apply":  # part of an open qa fix round: undone if the round stalls
        entry["round"] = fx["tag"]


def _of(step_name, key):
    return key == step_name or key.startswith(step_name + "/")


def _bg_before(L, a, st):
    """What a background step's run starts from (its records, their images, its saved parameters); kept across calls
    while its job runs, so the run's history entry goes back to the state before its first call."""
    open_ = L.asset(a.uid).get(BG_OPEN) or {}
    if st.name in open_:
        return open_[st.name]
    recs = {k: r for k, r in L.asset(a.uid)["steps"].items() if _of(st.name, k)}
    return json.loads(json.dumps({"records": recs, "images": txn.images_of(L, recs),
                                  "params": a.explicit.get("step_params", {}).get(st.name)}, default=str))


def _bg_history(L, a, st, before):
    """After a background step's call: while its job runs, keep `before`; once the run settled and released other
    results, a history entry lets vb.rollback undo it like any other run (records, images, parameters)."""
    from . import worker
    rec = L.asset(a.uid)
    now = {k: r for k, r in rec["steps"].items() if _of(st.name, k)}
    open_ = rec.setdefault(BG_OPEN, {})
    if any(r.get("job") and worker.status(r["job"])["state"] in worker.ACTIVE for r in now.values()):
        open_[st.name] = before
        return
    open_.pop(st.name, None)
    if not open_:
        rec.pop(BG_OPEN)

    def released(recs):
        return {k: r.get("output_digest") for k, r in recs.items() if r.get("state") == "done"}

    if released(now) == released(before["records"]):
        return
    entry = {"run": uuid.uuid4().hex[:12], "key": st.name, "step": st.name, "prev": None, "replaced": {},
             "mods": {}, "marks": {}, "inplace": {}, "uvs": [], "asset": {}, "params": [before["params"]],
             "records": before["records"], "images": before["images"]}
    _tag(rec, entry)
    hist = rec.setdefault("history", [])
    hist.append(entry)
    trim_history(hist)


def _undo_background(a, L, h):
    """Undo a background step's run: stop its running job, bring back its records and images."""
    from . import worker
    steps = L.asset(a.uid)["steps"]
    mine = [k for k in steps if _of(h["step"], k)]
    for k in mine:
        jid = steps[k].get("job")
        if jid and worker.status(jid)["state"] in worker.ACTIVE:
            worker.cancel(jid)
    now = txn.images_of(L, {k: steps[k] for k in mine})
    for k in mine:
        del steps[k]
    steps.update(json.loads(json.dumps(h["records"])))
    txn.restore_images(L, h["images"], now)
    (L.asset(a.uid).get(BG_OPEN) or {}).pop(h["step"], None)


def trim_history(hist):
    """Drop the oldest runs beyond HISTORY (with their kept objects); runs of an open atomic finalize or qa fix round
    stay."""
    while len(hist) > HISTORY and not hist[0].get("atomic") and not hist[0].get("round"):
        for hname in hist.pop(0)["replaced"].values():
            h = bpy.data.objects.get(hname)
            if h is not None:
                d = h.data
                bpy.data.objects.remove(h, do_unlink=True)
                if d is not None and d.users == 0:
                    txn._remove_id(d)


def adopt(name):
    """The object (a VibeBlend output) counts as authored for every step that produced it: those steps keep it and
    report locked (inputs as at adoption) or frozen (inputs changed since); force=[name] lifts the adoption."""
    o = bpy.data.objects.get(name)
    if o is None:
        return f"adopt {name}: no such object"
    prov, uid, L = protect.provenance(o), ids.uid(o), ledger.current()
    hits = []
    for auid, arec in L.data["assets"].items():
        for key, rec in (arec.get("steps") or {}).items():
            for final, info in (rec.get("outputs") or {}).items():
                if info.get("uid") == uid and key in prov:
                    hits.append((auid, arec.get("name"), key, rec, final, info))
    if not hits:
        return f"adopt {name}: not a VibeBlend output"
    # clean: intake assets only
    intake_asset = any("clean" in (L.data["assets"][h[0]].get("steps") or {}) for h in hits)
    can = [c.name for c in sorted(REGISTRY.values(), key=lambda c: (c.order, c.name))
           if c.adoptable and (intake_asset or c.name != "clean")]
    keep = [h for h in hits if getattr(REGISTRY.get(h[2].split("/", 1)[0]), "adoptable", False)]
    if not keep:
        steps = sorted({h[2] for h in hits})
        return (f"adopt {name}: {', '.join(steps)} rebuild{'s' if len(steps) == 1 else ''} it from its inputs; "
                f"adopt keeps outputs of {', '.join(can[:-1])} and {can[-1]}")
    hits = keep
    keys = []
    for auid, aname, key, rec, final, info in hits:
        cls = REGISTRY.get(key.split("/", 1)[0])
        ikey = rec.get("input_key")
        if cls is not None and aname:
            try:
                a = _asset.resolve("#" + aname)
                st = cls()
                params, per_obj = resolve_params(st, a)
                ikey = st.input_key(Context(a, st, key, params, per_obj, rec))
            except Exception:  # noqa: BLE001 - asset renamed or unresolvable: keep the recorded key
                pass
        fps = protect.fingerprint(o, info["fp"].keys())
        protect.stamp(o, key, rec.get("run"), fps)
        outs = dict(rec["outputs"])
        outs[final] = dict(info, fp=fps, adopted=ikey)
        state = "done" if rec.get("state") in ("edited", "conflict") else rec.get("state")  # stale shows if not
        L.set_step(auid, key, dict({k: v for k, v in rec.items() if k != "error" or state != "done"},
                                   outputs=outs, state=state))
        keys.append(key)
    L.save()
    order = {c.name: (c.order, c.name) for c in REGISTRY.values()}
    keys.sort(key=lambda k: order.get(k.split("/", 1)[0], (999, k)))
    return f"adopt {name}: authored for {', '.join(keys)} (frozen when inputs change)"


QUIET = (": unchanged", ": no materials")


def run(name, target, force=None, dry_run=False, **call):
    """Run step name on target. force=True overwrites AI edits of outputs, force=['Name'] also hand edits of Name.
    With a window: one undo step per step run that did something (vb.finalize: one per step, spec 23)."""
    refusal = _guard_refusal(name, target, call)
    if refusal:
        return refusal
    if not dry_run and guard.tier() == "read" and getattr(REGISTRY.get(name), "pipeline", False):
        # tier read: a step would change the scene (and start worker jobs) only for the guard to undo the scene
        return guard.require("scene", f"{name} {_asset.resolve(target).name}")
    line = _run(name, target, force, dry_run, **call)
    if not dry_run and not line.endswith(QUIET):
        undo_point(name)
    return line


def _guard_refusal(name, target, call):
    """Permission guard (before any work): file-writing steps need tier files, and export needs an allowed folder."""
    if name not in guard.FILE_STEPS or guard.is_default():
        return None
    a = _asset.resolve(target)
    msg = guard.require("files", f"{name} {a.name}")
    if msg or name != "export":
        return msg
    from .steps.export import out_folder
    engine = call.get("engine") or a.config.get("engine") or "unreal"
    out = out_folder(a, engine, call, ledger.current().step(a.uid, f"export/{engine}"))
    out = bpy.path.abspath(out)               # '//' means next to the .blend, not a UNC path
    if not guard.allowed(out):
        return f"export {a.name}: refused: {out} not in the allowlist (VIBEBLEND_ALLOW)"
    return None


def undo_point(name):
    """GUI only (headless keeps its own checkpoints per call): Ctrl+Z goes back one VibeBlend step."""
    from .. import compat, executor
    if compat.has_window():
        executor.step_undo_point(f"VibeBlend {name}")


def unknown_params(st, call):
    """A call key that is no param of the step (and no one-shot key): the refusal line, else None. Without it a typo
    such as texle= would be kept as an explicit param and change nothing."""
    bad = sorted(k for k in call if k not in st.params and k not in ONE_SHOT)
    if not bad:
        return None
    known = sorted(st.params)
    return (f"unknown param{'s' if len(bad) > 1 else ''} {', '.join(repr(k) for k in bad)}"
            + _asset._suggest(bad[0], known) + f"; params: {', '.join(known) or 'none'} (vb.help('{st.name}'))")


def _run(name, target, force=None, dry_run=False, **call):
    st = REGISTRY[name]()
    a = _asset.resolve(target).register()
    bad = unknown_params(st, call)
    if bad:
        return f"{name} {a.name}: {bad}"
    L = ledger.current()
    L.asset(a.uid)["name"] = a.name
    L.names[a.uid] = a.name
    for p in a.parts:
        L.names[ids.uid(p)] = p.name
    if a.conflicts:
        for key in st.keys(a):
            L.set_step(a.uid, key, dict(L.step(a.uid, key) or {}, state="conflict"))
        L.save()
        return f"{name} {a.name}: conflict: shared with another asset: {', '.join(a.conflicts)}"
    flush()
    if hasattr(st, "run_all"):  # steps with background jobs (bake) run all their keys together
        before = None if dry_run else _bg_before(L, a, st)
        line = st.run_all(a, force, dry_run, call)
        if before is not None:
            _bg_history(L, a, st, before)
        L.save()
        return f"{name} {a.name}: {line}"
    keys = st.call_keys(a, call) if hasattr(st, "call_keys") else st.keys(a)  # export: only the requested engine
    res = [(k, _run_key(st, a, k, force, dry_run, call)) for k in keys]
    L.save()
    if len(res) == 1:
        return f"{name} {a.name}: {res[0][1]}"
    if all(r == "unchanged" for _k, r in res):
        return f"{name} {a.name}: unchanged"
    return f"{name} {a.name}: " + "; ".join(f"{k.split('/', 1)[-1]} {r}" for k, r in res)


def _uv_history(L, t):
    """UV layers a run changed on meshes it did not create, as they were before (store files): vb.rollback."""
    import os
    import tempfile
    import numpy as np
    out = []
    for mesh, name, existed, data, active in t._uv_backups:
        if mesh in t._new:
            continue
        f = None
        if existed and data is not None:
            fd, tmp = tempfile.mkstemp(suffix=".npy")
            os.close(fd)
            try:
                np.save(tmp, np.asarray(data, dtype=np.float32))
                f = L.store.put_file(tmp, ".npy")
            finally:
                os.remove(tmp)
        out.append({"mesh": mesh.name, "layer": name, "existed": existed, "file": f, "active": active})
    return out


def _restore_uvs(L, entries):
    import numpy as np
    for e in reversed(entries):
        me = bpy.data.meshes.get(e["mesh"])
        if me is None:
            continue
        lay = me.uv_layers.get(e["layer"])
        if not e["existed"]:
            if lay is not None:
                me.uv_layers.remove(lay)
            continue
        path = L.store.path(e["file"]) if e.get("file") else None
        if path is None:
            continue
        data = np.load(path)
        if len(data) != len(me.loops) * 2:
            continue  # the mesh changed since: nothing to restore
        if lay is None:
            lay = me.uv_layers.new(name=e["layer"])
        lay.data.foreach_set("uv", data)
        if 0 <= e.get("active", -1) < len(me.uv_layers):
            me.uv_layers.active_index = e["active"]
        me.update()


def _restore_params(a, h):
    if "params" in h:  # the parameters this run saved go back with it
        sp = dict(a.explicit.get("step_params", {}))
        if h["params"][0] is None:
            sp.pop(h["step"], None)
        else:
            sp[h["step"]] = h["params"][0]
        a.set(step_params=sp)


def undo_refusal(a, entries, what=None):
    """Guard check before history entries are popped: undoing an export rewrites files in its folder (the refusal
    line when the tier or the allowlist forbids that, else None)."""
    if guard.is_default():
        return None
    what = what or f"rollback {a.name}"
    for h in entries:
        r = h.get("restore")
        if not r:
            continue
        msg = guard.require("files", what)
        if msg:
            return msg
        out = bpy.path.abspath(r["out"])
        if not guard.allowed(out):
            return f"{what}: refused: {out} not in the allowlist (VIBEBLEND_ALLOW)"
    return None


def rollback(target, to=None, steps=1):
    """Undo this asset's last step runs (or all runs after the last run of step `to`). Other assets stay untouched."""
    a = _asset.resolve(target)
    L = ledger.current()
    run = L.asset(a.uid).get("finalize")
    hist = L.asset(a.uid).setdefault("history", [])
    if run and run.get("atomic"):  # an open atomic run goes back as a whole
        from . import finalize
        msg = undo_refusal(a, [h for h in hist if h.get("atomic") == run["id"]])
        if msg:
            return msg
        n = finalize.discard(a, L, run)
        return f"rollback {a.name}: discarded the open atomic finalize run ({n} step run{'s' if n != 1 else ''} undone)"
    if to is not None:
        if not any(h["step"] == to for h in hist):
            return f"rollback {a.name}: no recorded run of {to!r} (history keeps the last {HISTORY} runs)"
        k = len(hist)
        while k and hist[k - 1]["step"] != to:
            k -= 1
        msg = undo_refusal(a, hist[k:])
    else:
        msg = undo_refusal(a, hist[max(0, len(hist) - steps):] if steps > 0 else [])
    if msg:
        return msg
    if to is not None:
        undo = []
        while hist and hist[-1]["step"] != to:
            undo.append(hist.pop())
    else:
        undo = [hist.pop() for _ in range(min(steps, len(hist)))]
    protect.runtime.in_step = True
    try:
        _undo(a, L, undo)
    finally:
        protect.runtime.in_step = False
    L.save()
    keys = ", ".join(h["key"] for h in undo) or "nothing"
    return f"rollback {a.name}: undid {keys}" + (f" -> after {to}" if to else "")


def _undo(a, L, undo):
    for h in undo:
        if "records" in h:  # bake, texture
            _undo_background(a, L, h)
            _restore_params(a, h)
            continue
        cur = L.step(a.uid, h["key"]) or {}
        if h.get("restore"):  # files on disk the run replaced (export)
            REGISTRY[h["step"]]().undo_files(h["restore"])
        inplace = h.get("inplace") or {}
        for final, info in cur.get("outputs", {}).items():
            o = ids.find(info["uid"])
            if info["uid"] in inplace:
                continue
            if o is not None and protect.provenance(o).get(h["key"], {}).get("run") == h["run"]:
                d = o.data
                bpy.data.objects.remove(o, do_unlink=True)
                if d is not None and d.users == 0:
                    txn._remove_id(d)
        for final, hname in h["replaced"].items():
            o = bpy.data.objects.get(hname)
            if o is None:
                continue
            o.name = final
            if o.data is not None:
                o.data.name = final
            o.use_fake_user = False
            u = o.get(ids.PROP, "")
            if u.startswith("hist-"):
                o[ids.PROP] = u[5:] or ids.uuid.uuid4().hex[:12]
            a.link_generated(o, working=o.get("vb_working", True))
        for obj_uid, stack in h["mods"].items():
            obj = ids.find(obj_uid)
            if obj is not None:
                txn.restore_modifiers_json(obj, stack)
                marks = h["marks"].get(obj_uid)
                if marks is None:
                    obj.pop(protect.MODS, None)
                else:
                    obj[protect.MODS] = marks
        _restore_uvs(L, h.get("uvs") or [])
        for uid, (names, rows) in (h.get("weights") or {}).items():
            obj = ids.find(uid)
            if obj is not None:
                txn.restore_weights(obj, names, rows)
        for uid, entry in inplace.items():
            o = ids.find(uid)
            if o is None:
                continue
            prov = protect.provenance(o)
            if entry is None:
                prov.pop(h["key"], None)
            else:
                prov[h["key"]] = entry
            o[protect.PROV] = json.dumps(prov, sort_keys=True)
            protect.forget(o)
        for k, v in (h.get("asset") or {}).items():
            if v is None:
                L.asset(a.uid).pop(k, None)
            else:
                L.asset(a.uid)[k] = v
        _restore_params(a, h)
        if h["prev"]:
            L.set_step(a.uid, h["key"], h["prev"])
        else:
            L.drop_step(a.uid, h["key"])
