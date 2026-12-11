"""Corrections as parameter changes with convergence (spec 16): vb.qa(target, fix='safe', max_iter=3).

Findings may carry an Action(step, param, value). A round takes the actions of the earliest step (the asset config
counts as pivot), merges them into one value per parameter (dicts key-wise, numbers by the larger value) and sets
them as explicit parameters. Then every step that was done before the loop and is not any more runs again in
pipeline order. export and engine_verify stay stale: they write outside the .blend.

The weighted finding score (error 10, warn 3, info 1) must fall each round. Otherwise the round is undone like a
discarded atomic finalize run (its step runs from the history, ledger records and generated images from a snapshot
taken when the round started, so nothing bakes again), its parameters go back to their old values and the loop
stops. A value a parameter already had in this loop is never set again,
which rules out inversions and cycles (the parameter history is the state hash).

fix='safe' never forces: a step that is edited, adopted, conflicting or needs something stops the loop and names
the step; a stop inside the reruns of a round undoes that round the same way. A bake or comparison job past its
budget pauses the loop; the next call resumes it without applying anything twice, and abandons it when one of the
round's parameters was changed in between."""
import json
import re
import uuid

from . import asset as _asset
from . import checks, finalize, ledger, status, step

W = {"error": 10, "warn": 3, "info": 1}
STOP = re.compile(r"\b(conflict|edited|locked|needs|failed|rolled back|refused)\b")
JOB = re.compile(r"\bjob (\d+) (queued|running)\b")
PROTECTED = ("edited", "locked", "frozen", "conflict", "missing", "failed")
OUTSIDE = 90  # steps from this order on write files outside the .blend (export, engine_verify)
MAX_CHARS = 200
WAIT = "fix waits for "  # the loop paused for a job: vb.qa reports only this


def score(findings):
    return sum(W.get(f.severity, 1) for f in findings)


def _key(v):
    return json.dumps(v, sort_keys=True)


class Busy(Exception):
    """The bake comparison still renders: scoring now would count its findings as zero."""


def active(a, budget_s=None):
    from .steps import bake_compare
    if bake_compare.refresh(a, budget_s):
        raise Busy((ledger.current().step(a.uid, bake_compare.KEY) or {}).get("job"))
    findings = checks.run(a)[0]
    waived = (ledger.current().asset(a.uid).get("qa") or {}).get("waived") or {}
    return [f for f in findings if f.id not in waived]


def _step_name(s):
    return "pivot" if s == "asset" else s


def _pipeline(a):
    reg = sorted(step.REGISTRY.values(), key=lambda c: (c.order, c.name))
    return [c for c in reg if c.pipeline and c.order < OUTSIDE and c().applies(a)]


def current(a, s, p):
    if s == "asset":
        return a.config.get(p)
    return step.resolve_params(step.REGISTRY[s](), a)[0].get(p)


def _explicit(a, s, p):
    if s == "asset":
        d = a.explicit
    else:
        d = a.explicit.get("step_params", {}).get(s, {}).get("*", {})
    return p in d, d.get(p)


def _set_explicit(a, s, p, present, value):
    if s == "asset":
        d = a._raw()
        if present:
            d[p] = value
        else:
            d.pop(p, None)
        a.holder[_asset.PROP] = json.dumps(d, sort_keys=True)
        return
    sp = dict(a.explicit.get("step_params", {}))
    mine = dict(sp.get(s, {}))
    common = dict(mine.get("*", {}))
    if present:
        common[p] = value
    else:
        common.pop(p, None)
    mine["*"] = common
    sp[s] = mine
    a.set(step_params=sp)


def merge(cur, val):
    """The value an action sets: a dict merges key-wise into the current dict (None drops a key)."""
    if not isinstance(val, dict):
        return val
    out = dict(cur) if isinstance(cur, dict) else {}
    for k, v in val.items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = v
    return out


def _bigger(x, y):
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return max(x, y)
    if isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        return [max(i, j) for i, j in zip(x, y)]
    return x


def _combine(vals):
    if all(isinstance(v, dict) for v in vals):
        out = {}
        for v in vals:
            for k, x in v.items():
                out[k] = _bigger(out[k], x) if k in out else x
        return out
    out = vals[0]
    for v in vals[1:]:
        out = _bigger(out, v)
    return out


def candidates(a, findings, seen):
    """{(step, param): new value} for the actions of `findings`, without values this loop already had."""
    groups = {}
    for f in findings:
        if f.action is not None:
            s, p, v = f.action
            groups.setdefault((s, p), []).append(v)
    out = {}
    for (s, p), vals in groups.items():
        cur, val = current(a, s, p), _combine(vals)
        if (s, p) == ("bake", "cage") and isinstance(val, dict) and isinstance(cur, (int, float)):
            cur = _cage_parts(a, cur)  # a number holds for every highlow part: a part action keeps the others
        new = merge(cur, val)
        if _key(new) == _key(cur) or _key(new) in seen.get(f"{s}.{p}", []):
            continue  # no change, or an inversion of an earlier round
        out[(s, p)] = new
    return out


def _cage_parts(a, num):
    L = ledger.current()
    parts = ((L.step(a.uid, "plan") or {}).get("data") or {}).get("parts", {})
    return {L.names.get(u, u): num for u, r in sorted(parts.items()) if r.get("workflow") == "highlow"}


def _changed(a, st):
    """'<step> <param>' of a paused round whose explicit value is no longer the one the loop left, else None."""
    for s_, p, present, old, new in st["changes"]:
        want = (True, new) if st["phase"] == "apply" else (present, old)
        have = _explicit(a, s_, p)
        if have[0] != want[0] or (want[0] and _key(have[1]) != _key(want[1])):
            return f"{s_} {p}"
    return None


def _blocker(a, name):
    """None when step `name` may run with fix='safe', else why not ('<step> <state>')."""
    stt = status.state(a, name)
    if stt == "done":
        order = step.REGISTRY[name].order
        for c in _pipeline(a):  # the change has to flow through every later step: a protected one stops it
            if c.order > order:
                s = status.state(a, c.name)
                if s in PROTECTED:
                    return f"{c.name} {s}"
        return None
    if stt == "stale":
        for c in _pipeline(a):
            if c.order >= step.REGISTRY[name].order:
                break
            s = status.state(a, c.name)
            if s not in step.SATISFIED:
                return f"{c.name} {s}"
    return f"{name} {stt}"


def rerun(a, before, budget_s=None, order=0):
    """Run again, in pipeline order, the steps in `before` (done at loop start) from `order` on that are no
    longer satisfied. -> (steps run, the line that stopped or paused the run or None, its step)."""
    ran = []
    for c in _pipeline(a):
        if c.name not in before or c.order < order or status.state(a, c.name) in step.SATISFIED:
            continue
        kw = {"budget_s": budget_s} if budget_s is not None and hasattr(c, "run_all") else {}
        body = step.run(c.name, a, **kw).split(": ", 1)[-1]
        ran.append(c.name)
        if JOB.search(body) or STOP.search(body):
            return ran, body, c.name
    return ran, None, None


def _open_round(a, st):
    """Snapshot before a round's parameters change; the step runs of the round carry its tag in the history."""
    st["tag"] = uuid.uuid4().hex[:8]
    st["snapshot"], st["images"] = finalize.snapshot(ledger.current(), a)


def _close_round(a, st, undo):
    """End a round: undo (stalled or stopped: everything back as before it, the parameters too) or keep it."""
    L = ledger.current()
    tag = st.pop("tag", None)
    records, images = st.pop("snapshot", None), st.pop("images", None)
    if undo:
        if tag and records is not None:
            finalize.undo_group(a, L, "round", tag, records, images)
        for s_, p, present, old, _v in st["changes"]:
            _set_explicit(a, s_, p, present, old)
    elif tag:
        finalize.release_group(L, a, "round", tag)


def _summary(st, left=0):
    out = []
    if st["log"]:
        n = st["ok"]
        reruns = [r for r in st["reruns"] if r not in st["targets"]]
        out.append(f"fixed in {n} round{'s' if n != 1 else ''}: " + ", ".join(st["log"])
                   + (f" (reruns: {', '.join(reruns)})" if reruns else ""))
    if st.get("stall"):
        out.append(st["stall"])
    if left:
        out.append(f"max_iter reached, {left} fixable left")
    text = "; ".join(out)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS - 1] + "…"


def _raised(findings, before):
    """'3 tex.seam, 2 bake.compare': the checks a stalled round set off, by count (finding ids not there before)."""
    from collections import Counter
    new = Counter(f.id.split(":", 1)[0] for f in findings if f.id not in set(before))
    return ", ".join(f"{n} {c}" for c, n in sorted(new.items(), key=lambda kv: (-kv[1], kv[0]))[:3])


def _new_state(a, budget_s=None):
    found = active(a, budget_s)
    return {"before": [c.name for c in _pipeline(a) if status.state(a, c.name) in step.SATISFIED],
            "seen": {}, "round": 0, "ok": 0, "score": score(found), "ids": sorted(f.id for f in found),
            "changes": [], "phase": None, "log": [], "targets": [], "reruns": [], "stall": None}


def _loop(a, st, max_iter, budget_s):
    """-> (text, keep the state for the next call)."""
    while True:
        if st["phase"]:
            ran, line, s = rerun(a, st["before"], budget_s)
            st["reruns"] += [r for r in ran if r not in st["reruns"]]
            if line and JOB.search(line):
                return f"{WAIT}{s} (job {JOB.search(line).group(1)}); call again", True
            if line:
                st["stall"], tail = None, f"fix stopped at {s}: {line[:80]}"
                if st["phase"] == "apply" and st["changes"]:  # never leave a round's unverified values behind
                    _close_round(a, st, undo=True)
                    tail += ", restored " + ", ".join(f"{s_} {p}" for s_, p, *_r in st["changes"])
                return "; ".join(x for x in (_summary(st), tail) if x), False
            if st["phase"] == "restore":
                return _summary(st), False
            findings = active(a, budget_s)
            new = score(findings)
            if new >= st["score"]:
                names = ", ".join(f"{s_} {p}" for s_, p, *_r in st["changes"])
                st["stall"] = f"fix stalled in round {st['round']} (score {st['score']} -> {new}), restored {names}"
                raised = _raised(findings, st.get("ids") or [])
                if raised:  # what the round set off: the reason the value did not help
                    st["stall"] += f"; it raised {raised}"
                if "snapshot" in st:  # undone from the snapshot: nothing runs again
                    _close_round(a, st, undo=True)
                    return _summary(st), False
                for s_, p, present, old, _v in st["changes"]:  # a state saved before snapshots: run back
                    _set_explicit(a, s_, p, present, old)
                st["phase"] = "restore"
                continue
            _close_round(a, st, undo=False)
            st["score"], st["ok"], st["phase"] = new, st["ok"] + 1, None
            st["ids"] = sorted(f.id for f in findings)
            st["log"] += [f"{s_} {p}={v!r}" for s_, p, _pr, _o, v in st["changes"]]
            st["changes"] = []
        else:
            findings = active(a, budget_s)
        cands = candidates(a, findings, st["seen"])
        if not cands:
            return _summary(st), False
        if st["round"] >= max_iter:
            left = sum(1 for f in findings if f.action is not None and (f.action.step, f.action.param) in cands)
            return _summary(st, left), False
        s0 = min({s for s, _p in cands}, key=lambda s: (step.REGISTRY[_step_name(s)].order, s != "asset"))
        why = _blocker(a, _step_name(s0))
        if why:
            stop = f"fix stopped at {_step_name(s0)}: {why} (fix='safe' never forces)"
            return "; ".join(x for x in (_summary(st), stop) if x), False
        if _step_name(s0) not in st["before"]:
            st["before"].append(_step_name(s0))
        changes = []
        _open_round(a, st)
        for (s, p), new in sorted(cands.items(), key=lambda kv: kv[0][1]):
            if s != s0:
                continue
            present, old = _explicit(a, s, p)
            seen = st["seen"].setdefault(f"{s}.{p}", [])
            seen += [k for k in (_key(current(a, s, p)), _key(new)) if k not in seen]
            _set_explicit(a, s, p, True, new)
            changes.append([s, p, present, old, new])
        st["round"] += 1
        st["changes"], st["phase"] = changes, "apply"
        if s0 not in st["targets"]:
            st["targets"].append(s0)


def fix(a, mode="safe", max_iter=3, budget_s=None):
    """Run the correction loop; -> the text for the qa head line ('' when there was nothing to fix)."""
    L = ledger.current()
    q = L.asset(a.uid).setdefault("qa", {})
    st = q.get("fix")
    try:
        why = _changed(a, st) if st else None
        if why:
            if st.get("tag"):  # the user's own runs since then stay: only the tag and snapshot go
                finalize.release_group(L, a, "round", st["tag"])
            text, keep = f"fix abandoned: {why} changed since round {st['round']}", False
        else:
            st = st or _new_state(a, budget_s)
            q["fix"] = st  # visible to step runs: they carry the round's tag in the history
            text, keep = _loop(a, st, max(0, int(max_iter)), budget_s)
    except Busy as e:
        text, keep = f"{WAIT}bake_compare (job {e.args[0]}); call again", st is not None
    except Exception:
        if st is not None and st.get("phase") == "apply":  # a bug never leaves a round half applied
            _close_round(a, st, undo=True)
        q.pop("fix", None)
        L.save()
        raise
    if keep:
        q["fix"] = st
    else:
        q.pop("fix", None)
    L.save()
    return text
