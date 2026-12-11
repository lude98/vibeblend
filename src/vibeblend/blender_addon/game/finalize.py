"""vb.finalize: the whole pipeline in one call, incremental and resumable (spec 2 #8, 14, 18, 20).

Runs every pipeline step that applies to the asset (plan .. export) in order; a done step answers 'unchanged' at no
cost. Background steps (bake, texture) get what is left of the call's budget: past it the call returns the job line
and the run stays open in the ledger, the next call resumes it (a job cancelled in between ends the run). Steps that
run in Blender itself do not start once the budget is used up (unchanged ones are passed), but every call gets
at least one step done. After the
last step vb.qa reports (it never blocks: budgets and findings are advice).

atomic=True makes the run all-or-nothing. Its step runs stay in the asset's history (not trimmed while the run is
open) next to a snapshot of the ledger records and generated images from before the run. A failed or conflicting
step, a cancelled job or vb.rollback discards the whole run: the state before it comes back and the last export
stays the published one (export runs last, so nothing leaves the .blend before every step passed). The open run is
kept in the ledger, so it survives a save and load: vb.status shows it, vb.finalize resumes, vb.rollback discards.
Without atomic, steps released before a failure stay."""
import json
import re
import time
import uuid

from . import asset as _asset
from . import ledger, protect, status, step, txn, worker

DEFAULT_BUDGET_S = 60.0  # below the bridge timeout; background jobs keep running after it
REC = "finalize"         # key of the open run in the asset's ledger record
LINE_W = 80
MAX_LINES = 15
MAX_CHARS = 1200         # spec 20: a full run <= 15 lines, <= 300 tokens

STOP = re.compile(r"(?:^|; )(?:\S+ )?(?:needs |edited by |conflict|rolled back|failed|refused)")
JOB = re.compile(r"\bjob (\S+) (?:queued|running)\b")
JOB_END = re.compile(r"\bjob (\S+) (?:failed|cancelled|conflict)\b")
WOULD = re.compile(r"\bwould (?:run|bake|compose)\b")


def pipeline(a):
    reg = sorted(step.REGISTRY.values(), key=lambda c: (c.order, c.name))
    return [c for c in reg if c.pipeline and c().applies(a)]


def _keys(c, a):
    st = c()
    return st.call_keys(a, {}) if hasattr(st, "call_keys") else st.keys(a)


def _outcome(a, c, body):
    """'ok', 'wait' or 'stop' for the answer of step c."""
    if JOB.search(body):
        return "wait"
    if STOP.search(body) or JOB_END.search(body):
        return "stop"
    L = ledger.current()
    recs = [L.step(a.uid, k) for k in _keys(c, a)]
    return "ok" if all(r and r.get("state") == "done" for r in recs) else "stop"


# atomic runs ------------------------------------------------------------------------------------------------------
_images = txn.images_of
_restore_images = txn.restore_images


def _open(a, L, atomic):
    run = {"id": uuid.uuid4().hex[:8], "atomic": bool(atomic), "started": time.time()}
    if atomic:
        run["snapshot"], run["images"] = snapshot(L, a)
    L.asset(a.uid)[REC] = run
    return run


def staged(L, a, run):
    return sum(h.get("atomic") == run["id"] for h in L.asset(a.uid).get("history", []))


def snapshot(L, a):
    """(ledger step records, generated images) of the asset now, for undo_group."""
    steps = L.asset(a.uid)["steps"]
    return json.loads(json.dumps(steps, default=str)), _images(L, steps)


def undo_group(a, L, field, gid, records, images):
    """Undo a group of step runs: cancel running jobs, undo the newest history runs tagged field == gid, then bring
    back the ledger records and generated images of the snapshot (bake and texture units keep no history, only
    records). Nothing runs again. -> the number of runs undone."""
    hist = L.asset(a.uid).setdefault("history", [])
    k = len(hist)
    while k and hist[k - 1].get(field) == gid:
        k -= 1
    msg = step.undo_refusal(a, hist[k:])
    if msg:                       # before anything is popped or cancelled: the history stays intact
        raise PermissionError(msg)
    for rec in L.asset(a.uid)["steps"].values():
        jid = rec.get("job")
        if jid and worker.status(jid)["state"] in ("queued", "running"):
            worker.cancel(jid)
    undo = []
    while hist and hist[-1].get(field) == gid:
        undo.append(hist.pop())
    protect.runtime.in_step = True
    try:
        step._undo(a, L, undo)
        now = _images(L, L.asset(a.uid)["steps"])
        L.asset(a.uid)["steps"] = records or {}
        _restore_images(L, images or {}, now)
    finally:
        step.flush()
        protect.runtime.in_step = False
    return len(undo)


def release_group(L, a, field, gid):
    """Keep a group's runs as ordinary history: drop the tag, then trim to HISTORY."""
    hist = L.asset(a.uid).setdefault("history", [])
    for h in hist:
        if h.get(field) == gid:
            h.pop(field)
    step.trim_history(hist)


def discard(a, L, run):
    """Undo an open atomic run (its step runs, ledger records and images); returns the number of runs undone."""
    n = undo_group(a, L, "atomic", run["id"], run.get("snapshot"), run.get("images"))
    L.asset(a.uid).pop(REC, None)
    L.save()
    return n


def _commit(a, L, run):
    release_group(L, a, "atomic", run["id"])
    L.asset(a.uid).pop(REC, None)


def open_line(a, L):
    """vb.status line of an open run, or None."""
    run = L.asset(a.uid).get(REC)
    if not run:
        return None
    since = time.strftime("%H:%M", time.localtime(run.get("started", 0)))
    if run.get("atomic"):
        n = staged(L, a, run)
        return (f"finalize atomic run open since {since}, {n} step run{'s' if n != 1 else ''} staged: "
                f"vb.finalize(..., atomic=True) resumes, vb.rollback discards")
    wait = run.get("wait") or {}
    return f"finalize run open since {since}" + (f", waits for {wait['step']} (job {wait['job']})" if wait else "")


# output ---------------------------------------------------------------------------------------------------------
def _fit(name, body, w=LINE_W):
    s = f"  {name}: {body}"
    if len(s) <= w:
        return s
    head, sep, tail = body.partition(" | ")
    room = w - len(name) - 4 - len(tail) - 4
    if sep and room >= 20:  # keep the warning, shorten the summary
        return f"  {name}: {head[:room].rstrip()}… | {tail}"
    return s[:w - 1] + "…"


def _compose(head, done, qa_lines=()):
    lines = [head] + [_fit(n, b) for n, b in done]
    if len(lines) + min(1, len(qa_lines)) > MAX_LINES:
        keep = MAX_LINES - 2 - min(1, len(qa_lines))
        lines = lines[:keep + 1] + [f"  +{len(done) - keep} more steps (vb.status)"]
    for i, q in enumerate(qa_lines):
        q = ("  qa: " + q) if i == 0 else "    " + q
        q = q if len(q) <= LINE_W + 20 else q[:LINE_W + 19] + "…"
        if i and (len(lines) >= MAX_LINES or sum(len(x) + 1 for x in lines) + len(q) > MAX_CHARS):
            break
        lines.append(q)
    return "\n".join(lines)


def _qa(a, budget_s):
    from . import checks
    text = checks.qa(a, budget_s=budget_s)
    first, *rest = text.split("\n")
    return [first.split(": ", 1)[-1]] + rest


# several assets -------------------------------------------------------------------------------------------------
def _top_holders():
    """Registered holders of the scene that are not nested in another registered holder."""
    import bpy
    holders = _asset._registered_holders(bpy.context.scene)
    inner = {n.as_pointer() for h in holders for n in _asset.nested(h)}
    return [h for h in holders if h.as_pointer() not in inner]


def _cap(lines):
    """Head and asset lines first; what does not fit in MAX_LINES / MAX_CHARS becomes '+N more'."""
    if len(lines) <= MAX_LINES and sum(len(x) + 1 for x in lines) - 1 <= MAX_CHARS:
        return "\n".join(lines)
    for k in range(len(lines) - 1, 0, -1):
        cut = lines[:k] + [f"  +{len(lines) - k} more (vb.qa per asset)"]
        if len(cut) <= MAX_LINES and sum(len(x) + 1 for x in cut) - 1 <= MAX_CHARS:
            return "\n".join(cut)
    return lines[0]


def finalize_all(targets=None, budget_s=None):
    t0 = time.perf_counter()
    budget = DEFAULT_BUDGET_S if budget_s is None else max(0.0, float(budget_s))
    if isinstance(targets, str):
        targets = [targets]
    items = list(targets) if targets else _top_holders()
    if not items:
        return "finalize_all: no assets (vb.asset('#Name') registers one)"
    assets = [_asset.resolve(t) for t in items]
    if not targets:
        assets.sort(key=lambda a: a.name)
    counts = {"changed": 0, "up to date": 0, "waiting": 0, "stopped": 0}
    rows = []
    for a in assets:
        left = max(0.0, budget - (time.perf_counter() - t0))
        try:
            text = finalize(a, budget_s=left)
        except Exception as e:  # noqa: BLE001 - one asset's failure never ends the others
            text = f"failed: {type(e).__name__}: {e}"
        first = text.split("\n", 1)[0]
        pre = f"finalize {a.name}: "
        body = first[len(pre):] if first.startswith(pre) else first
        if JOB.search(body) or body.startswith("paused"):
            counts["waiting"] += 1
        elif STOP.search(body) or body.startswith(("failed", "stopped")):
            counts["stopped"] += 1
        elif body.startswith("unchanged"):
            counts["up to date"] += 1
        else:
            counts["changed"] += 1
        rows.append(_fit(a.name, body))
    head = (f"finalize_all {len(assets)} assets: {counts['changed']} changed, {counts['up to date']} up to date, "
            f"{counts['waiting']} waiting, {counts['stopped']} stopped")
    from . import setchecks
    try:
        found = setchecks.run(assets)
    except Exception as e:  # noqa: BLE001 - the set checks are advice
        found = []
        rows.append(f"  set: checks failed: {type(e).__name__}: {e}"[:LINE_W])
    for f in found:
        rows.append(f"  set: {f.id} {f.severity} {f.text}" + (f" -> {f.fix}" if f.fix else ""))
    return _cap([head] + rows)


# dry run --------------------------------------------------------------------------------------------------------
NEEDS = re.compile(r"\bneeds (\w+) \(")


def _dry(a, run):
    """Steps that will run (their inputs changed, or they never ran) and steps that run only if an earlier step's
    outputs change (their answer now is 'needs <earlier> (stale)')."""
    L = ledger.current()
    sure, maybe, unchanged, block = [], [], 0, None
    for c in pipeline(a):
        body = step.run(c.name, a, dry_run=True).split(": ", 1)[-1]
        m = NEEDS.search(body)
        fresh = not any(L.step(a.uid, k) for k in _keys(c, a))
        if WOULD.search(body):
            sure.append(c.name)
        elif m and m.group(1) in sure + maybe:
            (sure if fresh else maybe).append(c.name)
        elif body == "unchanged":
            unchanged += 1
        else:
            block = f"{c.name}: {body}"
            break
    if sure:
        line = f"finalize {a.name}: would run {', '.join(sure)}"
        if maybe:
            line += f", then if their outputs change {', '.join(maybe)}"
        line += f" ({unchanged} unchanged)"
    else:
        line = f"finalize {a.name}: unchanged ({unchanged} steps)"
    if block:
        line += f"; stops at {block}"
    note = open_line(a, L) if run else None
    return line + (f"; {note}" if note else "")


# the run --------------------------------------------------------------------------------------------------------
def finalize(target, budget_s=None, atomic=False, dry_run=False):
    a = _asset.resolve(target).register()
    L = ledger.current()
    if a.conflicts:
        return f"finalize {a.name}: conflict: shared with another asset: {', '.join(a.conflicts)}"
    run = L.asset(a.uid).get(REC)
    if dry_run:
        return _dry(a, run)
    t0 = time.perf_counter()
    budget = DEFAULT_BUDGET_S if budget_s is None else max(0.0, float(budget_s))
    if run and bool(run.get("atomic")) != bool(atomic):
        wait = run.get("wait") or {}
        busy = wait.get("job") and worker.status(wait["job"])["state"] in ("queued", "running")
        if run.get("atomic") or busy:
            since = time.strftime("%H:%M", time.localtime(run.get("started", 0)))
            if run.get("atomic"):
                return (f"finalize {a.name}: conflict: an atomic run is open since {since}; "
                        f"vb.finalize('#{a.name}', atomic=True) resumes it, vb.rollback('#{a.name}') discards it")
            return (f"finalize {a.name}: conflict: a run without atomic waits for job {wait['job']} since {since}; "
                    f"vb.finalize('#{a.name}') resumes it, vb.cancel('{wait['job']}') ends it")
        run = None  # a finished non-atomic run: start the atomic one
    stop = None
    if run and run.get("wait"):
        wait = run.pop("wait")
        st = worker.status(wait["job"])["state"] if wait.get("job") else None
        if st in ("cancelled", "failed", "conflict"):
            stop = (wait["step"], f"job {wait['job']} {st}")
    resumed = run is not None
    if run is None:
        run = _open(a, L, atomic)
    done, unchanged, outcome, order, worked = [], 0, None, -1, 0
    while stop is None:
        c = next((c for c in pipeline(a) if c.order > order), None)
        if c is None:
            break
        order = c.order
        left = budget - (time.perf_counter() - t0)
        job = hasattr(c, "run_all")
        if left <= 0 and not job and worked:  # every call gets at least one step done
            if step.run(c.name, a, dry_run=True).endswith(": unchanged"):  # nothing to do: no reason to stop
                unchanged += 1
                continue
            outcome = ("paused", c.name)
            break
        try:
            line = step.run(c.name, a, **({"budget_s": max(0.0, left)} if job else {}))
        except Exception as e:  # noqa: BLE001 - a bug in a step ends the run like a failure, never a traceback
            line = f"failed: {type(e).__name__}: {e}"
        pre = f"{c.name} {a.name}: "
        body = line[len(pre):] if line.startswith(pre) else line
        kind = _outcome(a, c, body)
        if kind == "ok":
            if body == "unchanged":
                unchanged += 1
            else:
                done.append((c.name, body))
                worked += 1
        elif kind == "wait":
            run["wait"] = {"step": c.name, "job": JOB.search(body).group(1)}
            outcome = ("wait", c.name, body)
            break
        else:
            stop = (c.name, body)
    secs = time.perf_counter() - t0
    if stop is not None:
        if run.get("atomic"):
            try:
                n = discard(a, L, run)
            except PermissionError as e:      # the export folder is off limits now: the run stays open
                return _compose(f"finalize {a.name}: stopped at {stop[0]}: {stop[1]}; atomic run kept ({e})", [])
            return _compose(f"finalize {a.name}: stopped at {stop[0]}: {stop[1]}; atomic run discarded "
                            f"({n} step run{'s' if n != 1 else ''} undone, the state before it is back)", [])
        L.asset(a.uid).pop(REC, None)
        L.save()
        kept = "; the steps before it stay released" if done or resumed else ""
        return _compose(f"finalize {a.name}: stopped at {stop[0]}: {stop[1]}{kept}", done)
    if outcome is not None:
        L.save()
        tag = " (atomic run open)" if run.get("atomic") else ""
        if outcome[0] == "wait":
            head = f"finalize {a.name}: waits for {outcome[1]}: {outcome[2]}; call again to resume{tag}"
        else:
            head = (f"finalize {a.name}: paused before {outcome[1]} (budget {budget:g} s used); "
                    f"call again to resume{tag}")
        return _compose(head, done)
    atomic_done = run.get("atomic") and (done or resumed)
    if run.get("atomic"):
        _commit(a, L, run)
    else:
        L.asset(a.uid).pop(REC, None)
    L.save()
    qa = _qa(a, max(0.0, budget - (time.perf_counter() - t0)))
    if not done and not resumed:
        return f"finalize {a.name}: unchanged ({unchanged} steps); qa {qa[0]}"
    head = (f"finalize {a.name}: done in {secs:.1f}s ({len(done)} ran, {unchanged} unchanged)"
            + ("; atomic run released" if atomic_done else ""))
    return _compose(head, done, qa)
