"""Step states computed from the file and the ledger (never trusted blindly: reconciles after undo, load, restore).

States: todo, done, stale, edited, conflict, missing, failed; with adopted outputs locked (inputs as at adoption)
or frozen (inputs changed since)."""
import json

from . import facets, ids, ledger, paint, profile, protect, step

_SEVERITY = ("conflict", "failed", "edited", "missing", "stale", "frozen", "todo", "locked", "done")
WHO = {"ai": "AI code", "human": "hand"}


def _name(uid, fallback="?"):
    o = ids.find(uid)
    return o.name if o is not None else fallback


def _same(x, y):
    return json.dumps(x, sort_keys=True, default=str) == json.dumps(y, sort_keys=True, default=str)


def _changed(a, st, rec, params):
    """Why the input key moved, as far as the record tells (older records name no reason): the step's version,
    params and config keys (set by the user, or defaults that changed with an update or the file's profile) and
    upstream steps whose outputs changed."""
    out = []
    if rec.get("version") not in (None, st.version):
        out.append(f"step updated v{rec['version']}->v{st.version}")
    common, _per_obj = step._explicit_params(a, st.name)
    user = set(a.explicit) | set(common)
    file_prof = set(profile.file_profile(a.scene))
    keys = {"set": [], "profile": [], "defaults": []}

    def sort(k):
        keys["set" if k in user else "profile" if k in file_prof else "defaults"].append(k)
    old = rec.get("params")
    if old is not None:
        for k in sorted(set(old) | set(params)):
            if not _same(old.get(k), params.get(k)):
                sort(k)
    if rec.get("cfg") is not None:
        cur = profile.key_config(a.config)
        for k in sorted(set(rec["cfg"]) | set(cur)):
            if k not in keys["set"] + keys["profile"] + keys["defaults"] and not _same(rec["cfg"].get(k), cur.get(k)):
                sort(k)
    for what, ks in (("params changed", keys["set"]), ("profile changed", keys["profile"]),
                     ("defaults changed", keys["defaults"])):
        if ks:
            out.append(f"{what}: {', '.join(ks[:3])}" + (" …" if len(ks) > 3 else ""))
    ups = rec.get("ups")
    if ups is not None:
        moved = []
        for k, dig in sorted(step.upstream_digests(a, st).items()):
            if ups.get(k) != dig and k.split("/", 1)[0] not in moved:
                moved.append(k.split("/", 1)[0])
        if moved:
            out.append(", ".join(moved) + " changed")
    if not out and ups is not None:
        out.append("inputs changed" + (f" ({', '.join(st.reads)})" if st.reads else ""))
    return "; ".join(out)


def clip(text, n):
    """text cut to n characters at the last '; ' (a whole note) or ', ' before n, marked with '…' when cut."""
    if len(text) <= n:
        return text
    cut = text[:n]
    for sep in ("; ", ", "):
        i = cut.rfind(sep)
        if i > n // 2:
            return cut[:i] + " …"
    return cut[:n - 1] + "…"


def _who(ps, info):
    """'hand', 'AI code' or 'hand (origin unknown)' for protect.state's 'edited_<kind>' (spec 15: the status shows
    that a change made before loading or in another Blender counts as human)."""
    kind = ps[7:]
    unknown = kind == "human" and protect.origin_unknown(ids.find(info["uid"]))
    return WHO.get(kind, kind) + (" (origin unknown)" if unknown else "")


def _key_state(a, key, cls, why=None):
    """The state of one step key; `why` (a list) gets the reason for edited, missing, stale and frozen: which object,
    edited by hand or by AI code, what changed."""
    def say(s, reason=""):
        if why is not None and reason:
            why.append(reason)
        return s
    rec = ledger.current().step(a.uid, key)
    if not rec:  # the ledger may be lost: outputs stamped by key in the file still count (spec 13)
        for final, info in step.stamped_outputs(a, key).items():
            ps = protect.state(ids.find(info["uid"]), key)
            if ps.startswith("edited"):
                return say("edited", f"{final} by {_who(ps, info)}, no ledger record")
        return "todo"
    if rec.get("state") == "conflict" or a.conflicts:
        return "conflict"
    for final, info in rec.get("outputs", {}).items():
        ps = protect.state(ids.find(info["uid"]), key)
        if ps == "missing":
            return say("missing", f"{final} deleted")
        if ps.startswith("edited"):
            maps = paint.painted(a) if key == "merge" else []
            return say("edited", f"{_name(info['uid'], final)} by {_who(ps, info)}"
                       + (f": painted {', '.join(maps)}" if maps else ""))
    for obj_uid, mods in rec.get("mods", {}).items():
        obj = ids.find(obj_uid)
        if obj is None:
            return say("missing", "a modified part was deleted")
        for mk in mods:
            if protect.find_modifier(obj, mk) is None:
                return say("edited", f"modifier removed from {obj.name}")
    if rec.get("state") == "failed":
        return "failed"
    if step.out_of_sync(key, rec):  # the file holds another run's outputs (undo, crash, older save)
        return say("stale", "the file holds another run: undo or an older save")
    if cls is None:
        return rec.get("state") or "done"
    st = cls()
    for up in st.requires(a):
        if state(a, up) not in step.SATISFIED:
            return say("stale", f"{up} not done")
    for obj_uid, mods in rec.get("mods", {}).items():
        obj = ids.find(obj_uid)
        for mk in mods:
            m = protect.find_modifier(obj, mk)
            if protect.modifier_params_changed(obj, m):  # the next run adopts the hand-set value
                return say("stale", f"{m.name} on {obj.name} set by hand: the next run keeps it")
    params, per_obj = step.resolve_params(st, a)
    facets.UNCAPTURED.clear()
    cur = st.input_key(step.Context(a, st, key, params, per_obj, rec))
    unseen = sorted(set(facets.UNCAPTURED))  # inputs hashed without their content: the key cannot vouch for them
    outs = rec.get("outputs", {})
    adopted = [i["adopted"] for i in outs.values() if "adopted" in i]
    if adopted:
        if len(adopted) < len(outs) and cur != rec.get("input_key"):
            return say("stale", _changed(a, st, rec, params))  # the other outputs still follow their inputs
        if all(k == cur for k in adopted):
            return "locked"
        return say("frozen", "adopted, " + (_changed(a, st, rec, params) or "inputs changed"))
    if unseen:  # spec 13: an input the step cannot capture leaves it stale (with its dependents)
        return say("stale", "untracked input: " + unseen[0] + (f" (+{len(unseen) - 1})" if len(unseen) > 1 else ""))
    if cur != rec.get("input_key"):
        return say("stale", _changed(a, st, rec, params))
    return "done"


STATUS_W = 156  # a grouped step line stays below 160 characters


def _worst(states):
    return min(states, key=_SEVERITY.index) if states else "todo"


def state(a, name):
    """State of a step (all its fan-out keys) or of one key such as 'bake/ao/body'."""
    cls = step.REGISTRY.get(name.split("/", 1)[0])
    if "/" in name or cls is None:
        return _key_state(a, name, cls)
    states = [_key_state(a, k, cls) for k in cls().keys(a)]
    return "done" if states and all(s == "done" for s in states) else _worst(states)


def _step_names(a):
    reg = sorted(step.REGISTRY.values(), key=lambda c: (c.order, c.name))
    names = [c.name for c in reg if c.pipeline and c().applies(a)]
    for k in ledger.current().asset(a.uid)["steps"]:
        n = k.split("/", 1)[0]
        if n not in names:
            names.append(n)
    return names


def format(a):
    """One header line plus one line per step."""
    L = ledger.current()
    head = f"{a.name}: {len(a.parts)} parts"
    if a.conflicts:
        head += f", conflict: shared with another asset: {', '.join(a.conflicts)}"
    lines = [head]
    from . import finalize
    fin = finalize.open_line(a, L)
    if fin:
        lines.append(fin)
    recorded = L.asset(a.uid)["steps"]
    for n in _step_names(a):
        cls = step.REGISTRY.get(n)
        keys = cls().keys(a) if cls else sorted(k for k in recorded if k.split("/", 1)[0] == n)
        states = [(k, _key_state(a, k, cls)) for k in keys]
        if len(states) == 1:
            k, _s = states[0]
            why = []
            s = _key_state(a, k, cls, why)
            rec = recorded.get(k) or {}
            line = f"{n} {s}"
            if why:
                line += f" ({why[0][:90]})"
            if s == "done" and rec.get("summary"):
                line += " · " + clip(rec["summary"], 80)
            elif s in ("failed", "conflict") and rec.get("error"):
                line += " · " + rec["error"][:80]
        else:
            done = sum(s == "done" for _k, s in states)
            line = f"{n} {done}/{len(states)} done"
            group = getattr(cls, "status_group", None) if cls else None
            if group:  # many keys (bake): per state, how many keys of each group
                by = {}
                for k, s in states:
                    if s != "done":
                        g = by.setdefault(s, {})
                        g[group(k)] = g.get(group(k), 0) + 1
                for s in sorted(by, key=_SEVERITY.index):
                    piece = f", {s}: " + ", ".join(f"{g} {c}" for g, c in by[s].items())
                    if len(line) + len(piece) > STATUS_W:
                        line += ", …"
                        break
                    line += piece
            else:
                rest = [f"{s} ({L.names.get(k.split('/')[-1], k.split('/')[-1])})" for k, s in states if s != "done"]
                if rest:
                    line += ", " + ", ".join(rest[:4])
        lines.append(line)
    now = ledger.blender_version()
    older = sorted({r["blender"] for r in recorded.values() if r.get("blender") and r["blender"] != now
                    and r["blender"].rsplit(".", 1)[0] == now.rsplit(".", 1)[0]})
    if older:  # spec 13: a patch release is reported, it invalidates nothing
        lines.append(f"made with Blender {', '.join(older)}, now {now}: patch change, results kept")
    from . import worker
    for rec in recorded.values():  # background jobs are shown separately from the step states
        if rec.get("job"):
            s = worker.status(rec["job"])
            if s["state"] in worker.ACTIVE:
                lines.append("  " + worker.line(s))
    return "\n".join(lines)


def format_detail(a, name):
    """inspect pipeline:<asset>/<step or key>: per key its state with the reason, the params it ran with (the ones it
    repeats), its time, summary, outputs and files."""
    L = ledger.current()
    cls = step.REGISTRY.get(name.split("/", 1)[0])
    if cls is None and not L.step(a.uid, name):
        from .asset import _suggest
        known = [c for c in step.REGISTRY if not c.startswith("_")] + list(L.asset(a.uid)["steps"])
        return f"{a.name}: no step {name!r}" + _suggest(name, known)
    if name in step.REGISTRY:
        keys = cls().keys(a) or [name]
        keys += sorted(k for k in L.asset(a.uid)["steps"] if k.split("/", 1)[0] == name and k not in keys)
    else:
        keys = [name]
    out = [f"{a.name}/{name}: {len(keys)} key{'s' if len(keys) != 1 else ''}"] if len(keys) > 1 else []
    for k in keys[:DETAIL_KEYS]:
        rec = L.step(a.uid, k) or {}
        why = []
        s = _key_state(a, k, cls, why)
        line = f"{k} {s}" + (f" ({why[0]})" if why else "")
        if rec.get("time") is not None:
            line += f" {rec['time']:.1f}s"
        if rec.get("error") and s in ("failed", "conflict"):
            line += " · " + rec["error"][:160]
        elif rec.get("summary"):
            line += " · " + rec["summary"][:160]
        out.append(line)
        prm = {p: v for p, v in (rec.get("params") or {}).items() if v not in (None, False, "", [], {})}
        if prm:
            out.append("  params " + " ".join(f"{p}={_short(v)}" for p, v in sorted(prm.items()))[:240])
        names = list(rec.get("outputs") or {}) + list(rec.get("files") or {})
        if names:
            out.append("  outputs " + ", ".join(names[:6]) + (f" +{len(names) - 6}" if len(names) > 6 else ""))
    if len(keys) > DETAIL_KEYS:
        out.append(f"+{len(keys) - DETAIL_KEYS} more keys")
    return "\n".join(out)


DETAIL_KEYS = 24


def _short(v):
    t = json.dumps(v, default=str, separators=(",", ":")) if not isinstance(v, str) else v
    return t if len(t) <= 60 else t[:57] + "..."
