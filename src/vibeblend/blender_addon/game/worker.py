"""Bake worker control (spec section 18): jobs, one persistent worker process per session, job states in the ledger.

States: queued, running, ready (outputs complete, not yet released), done, conflict, cancelled, failed. One writing
job per asset; the same kind + input key + transaction mode resumes the active job. Liveness comes from the held
Popen object (poll()), never from os.kill(pid, 0), which terminates processes on Windows."""
import os
import shutil
import subprocess
import sys
import tempfile
import time

import bpy

from . import ledger
from .. import guard
from ..pids import alive as _pid_alive  # Windows: OpenProcess + exit code; os.kill(pid, 0) would terminate it
from .worker_main import read_json, write_json

IDLE_S = 300            # worker exits after this many seconds without work
LIMIT_S = 4 * 3600      # a running job beyond this is failed
KEEP_FINAL = 20         # finished job records kept in the ledger
ACTIVE = ("queued", "running", "ready")
FINAL = ("done", "conflict", "cancelled", "failed")
_W = {"proc": None, "log": None}


class JobConflict(Exception):
    pass


def sweep():
    """Delete worker session dirs of processes that no longer run (their jobs can never be released)."""
    base = os.path.join(tempfile.gettempdir(), "vibeblend")
    if not os.path.isdir(base):
        return 0
    n = 0
    for name in os.listdir(base):
        if not name.startswith("worker_"):
            continue
        try:
            pid = int(name[7:])
        except ValueError:
            continue
        if pid != os.getpid() and not _pid_alive(pid):
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)
            n += 1
    return n


def session_dir():
    d = os.path.join(tempfile.gettempdir(), "vibeblend", f"worker_{os.getpid()}")
    if not os.path.isdir(d):
        sweep()  # first use in this session
    os.makedirs(os.path.join(d, "jobs"), exist_ok=True)
    return d


def jobs_dir():
    return os.path.join(session_dir(), "jobs")


def alive():
    p = _W["proc"]
    return p is not None and p.poll() is None


def _cmd():
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "worker_main.py")
    args = ["--queue", jobs_dir(), "--idle", str(IDLE_S), "--watch-stdin"]
    exe = bpy.app.binary_path
    if exe and os.path.isfile(exe) and not os.path.basename(exe).lower().startswith("python"):
        return [exe, "-b", "--factory-startup", "--python", script, "--"] + args
    return [sys.executable, script] + args  # pip-bpy: the module imports bpy itself


def ensure():
    """PID of the running worker; starts one (low priority, no window) if there is none."""
    if alive():
        return _W["proc"].pid
    if _W["log"] is not None:
        _W["log"].close()
    with guard.trusted():            # our own worker, started from user code (vb.bake ...)
        return _start()


def _start():
    log = open(os.path.join(session_dir(), "worker.log"), "ab")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    else:
        kw["preexec_fn"] = lambda: os.nice(10)
    # stdin stays open as a lifeline: when this process ends, the worker sees EOF and exits
    proc = subprocess.Popen(_cmd(), stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, **kw)
    _W.update(proc=proc, log=log)
    return proc.pid


def _prune(L):
    final = sorted((r.get("created", 0), jid) for jid, r in L.jobs.items() if r.get("state") in FINAL)
    for _, jid in final[:-KEEP_FINAL] if len(final) > KEEP_FINAL else []:
        rec = L.jobs.pop(jid)
        if rec.get("state") != "failed":
            shutil.rmtree(rec.get("dir", ""), ignore_errors=True)


def submit(kind, payload, blend_ids, asset_uid, input_key, txn_mode):
    """Queue a job (or return the active one with the same kind, key and mode). Raises JobConflict when another
    writing job is active for the asset. txn_mode 'read' marks jobs that write nothing back (reimport checks)."""
    L = ledger.current()
    for jid in list(L.jobs):
        rec = L.jobs[jid]
        if rec.get("asset") != asset_uid:
            continue
        st = status(jid)["state"]
        if st not in ACTIVE:
            continue
        if (rec["kind"], rec["key"], rec["txn_mode"]) == (kind, input_key, txn_mode):
            return jid
        if txn_mode != "read" and rec["txn_mode"] != "read":
            raise JobConflict(f"conflict: job {jid} ({rec['kind']}, {st}) is active for this asset with other "
                              f"inputs; vb.cancel('{jid}') first")
    _prune(L)
    seq = int(L.data.get("job_seq", 0)) + 1
    L.data["job_seq"] = seq
    jid = str(seq)
    d = os.path.join(jobs_dir(), jid)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "out"))
    inp = None
    if blend_ids:
        inp = "input.blend"
        # absolute paths: the job reads the input from its own folder (image textures of materials stay found)
        bpy.data.libraries.write(os.path.join(d, inp), set(blend_ids), fake_user=True, path_remap="ABSOLUTE")
    now = time.time()
    pid = ensure()
    L.jobs[jid] = {"kind": kind, "asset": asset_uid, "key": input_key, "txn_mode": txn_mode, "state": "queued",
                   "dir": d, "created": now, "limit_s": LIMIT_S, "pid": pid}
    L.save()
    write_json(os.path.join(d, "job.json"), {"id": jid, "kind": kind, "payload": payload, "input": inp,
                                             "state": "queued", "created": now})
    return jid


def _set_spec_state(rec, state):
    p = os.path.join(rec["dir"], "job.json")
    spec = read_json(p)
    if spec and spec.get("state") in ("queued", "running"):
        spec["state"] = state
        write_json(p, spec)


def status(job_id):
    """{'id','kind','state','unit','done','total','alive','heartbeat','last_progress','outputs','error','dir'}"""
    L = ledger.current()
    rec = L.jobs.get(str(job_id))
    if rec is None:
        return {"id": str(job_id), "kind": None, "state": "unknown", "unit": "", "done": 0, "total": 0,
                "alive": False, "heartbeat": None, "last_progress": None, "outputs": {}, "error": "no such job",
                "dir": None, "info": {}}
    st = read_json(os.path.join(rec["dir"], "status.json"), {}) or {}
    p = _W["proc"]
    is_alive = p is not None and p.pid == rec.get("pid") and p.poll() is None
    state, err = rec["state"], rec.get("error")
    if state not in FINAL:
        ws = st.get("state", "queued")
        if not os.path.isfile(os.path.join(rec["dir"], "job.json")):
            # job folders live in this Blender session's temp dir; the ledger outlives it
            state, err = "failed", "job folder gone: its Blender session ended; run the step again"
        elif ws in ("ready", "failed", "cancelled"):
            state, err = ws, st.get("error")
        elif ws == "queued" and not is_alive:
            rec["pid"] = ensure()  # never started: a new worker picks it up
            is_alive = True
            L.save()
        elif ws == "running" and not is_alive:
            state, err = "failed", "worker process ended during the job"
        elif ws == "running" and time.time() - st.get("started", time.time()) > rec.get("limit_s", LIMIT_S):
            open(os.path.join(rec["dir"], "cancel"), "w").close()
            state, err = "failed", f"runtime limit {rec.get('limit_s', LIMIT_S)} s exceeded"
        else:
            state = ws
        if state != rec["state"]:
            rec["state"] = state
            if err:
                rec["error"] = err
            if state == "failed":
                _set_spec_state(rec, "failed")
            L.save()
    return {"id": str(job_id), "kind": rec["kind"], "state": state, "unit": st.get("unit", ""),
            "done": st.get("done", 0), "total": st.get("total", 0), "alive": is_alive,
            "heartbeat": st.get("heartbeat"), "last_progress": st.get("last_progress"),
            "outputs": st.get("outputs", {}), "error": err, "dir": rec["dir"], "info": st.get("info") or {}}


def wait(job_id, budget_s):
    """Wait at most budget_s seconds for the job to leave queued/running; returns its status either way."""
    end = time.time() + max(0.0, float(budget_s))
    while True:
        s = status(job_id)
        if s["state"] not in ("queued", "running") or time.time() >= end:
            return s
        time.sleep(min(0.05, max(0.0, end - time.time())))


def cancel(job_id):
    job_id = str(job_id)
    L = ledger.current()
    rec = L.jobs.get(job_id)
    if rec is None:
        return f"job {job_id}: no such job"
    s = status(job_id)
    if s["state"] in FINAL:
        return f"job {job_id} already {s['state']}"
    open(os.path.join(rec["dir"], "cancel"), "w").close()
    rec["state"] = "cancelled"
    L.save()
    return f"job {job_id} cancelled ({s['done']}/{s['total']} units were complete)"


def mark(job_id, state, error=None):
    """Release result of a ready job: 'done' after a successful swap, 'conflict' when inputs changed meanwhile."""
    L = ledger.current()
    rec = L.jobs[str(job_id)]
    rec["state"] = state
    if error:
        rec["error"] = error
    L.save()


def output_path(s, name):
    o = s["outputs"][name]
    return os.path.join(s["dir"], "out", *o["file"].split("/"))


def unit_name(unit):
    """A unit key with part uids as names (bake/curvature/72b7ecb9414f -> bake/curvature/Body)."""
    names = ledger.current().names
    return "/".join(names.get(x, x) if len(x) == 12 and all(c in "0123456789abcdef" for c in x) else x
                    for x in unit.split("/"))


def line(s):
    """One status line, e.g. 'job 42 running · bake/ao/body · 2/6 complete · last progress 3s ago'."""
    parts = [f"job {s['id']} {s['state']}"]
    if s.get("unit"):
        parts.append(unit_name(s["unit"]))
    if s.get("total"):
        parts.append(f"{s['done']}/{s['total']} complete")
    if s["state"] == "running" and s.get("last_progress"):
        parts.append(f"last progress {time.time() - s['last_progress']:.0f}s ago")
    if s["state"] in ("failed", "conflict") and s.get("error"):
        parts.append(s["error"])
    return " · ".join(parts)
