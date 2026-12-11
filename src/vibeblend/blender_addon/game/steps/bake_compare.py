"""bake_compare (run by vb.qa after bake, not a pipeline step): render comparison of the baked normal maps with their
references, attributed to part and island (bakecompare, spec 16). Background job 'bakecmp', cached by the digests
of the normal composes; read-only (it writes nothing into the scene). Without normal-mapped parts it is done at once,
without a job."""
import json

import bpy
import numpy as np

from .. import bakecompare, bakemaps, facets, ledger, status, step, worker
from .bake import _bake_objects, _plan, tiles_of

DEFAULT_BUDGET_S = 25.0
QA_BUDGET_S = 120.0
MAX_FAILS = 2  # jobs per input that may fail (one retry for a passing cause such as memory)
JOB_FIELDS = ("job", "job_key", "job_test")
WAYS = ("bevelbake", "highlow")
KEY = "bake_compare"


def _composes(a):
    """{texset: compose record} of the normal map (keys 'bake/normal' and 'bake/normal@<set>')."""
    out = {}
    for k, r in ledger.current().asset(a.uid).get("steps", {}).items():
        if k.count("/") == 1 and k.split("/")[1].partition("@")[0] == "normal" and r.get("state") == "done":
            out[k.partition("@")[2] or "main"] = r
    return out


def _counted(a):
    plan = _plan(a)
    return [u for u, p in sorted(plan.get("parts", {}).items()) if p.get("workflow") in WAYS]


@step.register
class BakeCompare(step.Step):
    name = KEY
    version = 1
    pipeline = False
    order = 75
    after = ("bake",)
    params = {"samples": 16}

    def keys(self, a):
        return [KEY]

    def key_for(self, a, params):
        comp = _composes(a)
        dig = [f"{t}={r.get('output_digest')}" for t, r in sorted(comp.items())] if _counted(a) and comp else ["none"]
        return facets.combine(self.name, str(bakecompare.VERSION), str(self.version), bpy.app.version_string,
                              json.dumps({k: params.get(k) for k in sorted(self.params)}, sort_keys=True), *dig)

    def input_key(self, ctx):
        return self.key_for(ctx.asset, ctx.params)

    def run_all(self, a, force, dry_run, call):
        L = ledger.current()
        rec = dict(L.step(a.uid, KEY) or {})
        jid = rec.get("job")
        active = bool(jid) and worker.status(jid)["state"] in worker.ACTIVE
        bs = status.state(a, "bake")
        if bs not in step.SATISFIED:
            if active:
                worker.cancel(jid)
                self._clear_job(a, rec)
            return f"needs bake ({bs})"
        params, _ = step.resolve_params(self, a, call)
        test = {"faults": list(call["faults"])} if call.get("faults") else {}
        ikey = self.key_for(a, params)
        if (rec.get("state") == "done" and rec.get("input_key") == ikey and not force and not active
                and (rec.get("data") or {}).get("test", {}) == test):
            return "unchanged"
        if dry_run:
            return "would compare"
        comp = _composes(a)
        if not _counted(a) or not comp:  # nothing normal-mapped: done without a job (Review Focus 1)
            if active:
                worker.cancel(jid)
            L.set_step(a.uid, KEY, {"state": "done", "input_key": ikey, "params": params, "version": self.version,
                                    "summary": "no normal-mapped parts", "files": {},
                                    "data": {"islands": {}, "files": {}, "parts": [], "views": [], "test": test},
                                    "output_digest": facets.combine("none")})
            L.save()
            return "no normal-mapped parts"
        job_key = facets.combine(ikey, json.dumps(test, sort_keys=True))
        if active and rec.get("job_key") != job_key:
            worker.cancel(jid)
            active = False
        if (not active and not force and rec.get("state") == "failed" and rec.get("failed_key") == job_key
                and rec.get("fails", 0) >= MAX_FAILS):  # the same input failed twice: no new job until it changes
            return f"failed: {rec.get('error')}"
        if not active:
            payload, objs = self._payload(a, params, test, comp)
            meta = payload.pop("parts_meta")
            jid = worker.submit("bakecmp", payload, objs, a.uid, job_key, "read")
            rec.update(job=jid, job_key=job_key, job_test=test, job_parts=meta,
                       job_views=payload["views"], job_res=payload["res"])
            L.set_step(a.uid, KEY, rec)
            L.save()
        budget = call.get("budget_s")
        s = worker.wait(jid, DEFAULT_BUDGET_S if budget is None else float(budget))
        if s["state"] in ("queued", "running"):
            return worker.line(s)
        if s["state"] != "ready":
            err = s.get("error") or s["state"]
            self._fail(a, rec, jid, err)
            return f"failed: {err}"
        return self._release(a, jid, s, ikey, params, rec)

    def _payload(self, a, params, test, comp):
        from .. import checks, bakechecks
        ctx = checks.QaCtx(a)
        bake = _bake_objects(a)
        plan = _plan(a)
        bevel = ((ledger.current().step(a.uid, "hardsurface") or {}).get("data") or {}).get("bevel") or {}
        counted = set(_counted(a))
        parts, meta, objs, pts = [], [], set(), []
        for i, (uid, o) in enumerate(sorted(bake.items(), key=lambda kv: kv[1].name)):
            info = plan.get("parts", {}).get(uid, {})
            way, t = info.get("workflow"), info.get("texset", "main")
            highs = bakemaps.high_objects(a, uid) if way == "highlow" else []
            isl = (bakechecks.poly_islands(ctx, o, tiles=tiles_of(a, t)).tolist() if uid in counted and t in comp
                   else None)  # every UDIM tile of the layout: the worker gets the normal map as a tiled image
            relief = float(np.percentile(bakemaps.high_distances(o, highs), 95)) if highs else 0.0
            unit = (ledger.current().step(a.uid, bakemaps.unit_key("normal", t, uid)) or {}).get("unit") or {}
            ext = float(unit["extrusion"]) if highs and unit.get("extrusion") and not unit.get("cage_object") else None
            parts.append({"index": i, "low": o.name, "way": way, "texset": t, "isl": isl,
                          "highs": [h.name for h in highs], "bevel": bevel.get(uid), "relief": relief, "ext": ext})
            meta.append({"uid": uid, "count": isl is not None})
            objs.add(o)
            objs |= set(highs)
            for x in [o] + highs:
                co = np.empty(len(x.data.vertices) * 3, dtype=np.float64)
                x.data.vertices.foreach_get("co", co)
                mw = np.array(x.matrix_world, dtype=np.float64)
                pts.append(co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3])
        allp = np.concatenate(pts) if pts else np.zeros((1, 3))
        views = bakecompare.views(allp.min(0).tolist(), allp.max(0).tolist())
        res = bakecompare.render_px(ctx, max(v["size"] for v in views))
        maps = {}
        for t, r in comp.items():
            names = bakemaps.map_names(r.get("files", {}))  # UDIM: .1001, .1002, ...
            paths = [ledger.current().store.path(r["files"][n]) for n in names]
            if paths:
                maps[t] = paths[0] if len(paths) == 1 else paths
        payload = {"res": res, "samples": int(params["samples"]), "faults": test.get("faults", []), "views": views,
                   "parts": parts, "maps": maps, "parts_meta": meta}
        return payload, objs

    def _fail(self, a, rec, jid, err):
        """Record a failed job: the old islands go (vb.qa reports bake.compare:render), fails counts per input."""
        key = rec.get("job_key")
        fails = rec.get("fails", 0) + 1 if rec.get("failed_key") == key else 1
        rec.pop("data", None)
        self._clear_job(a, rec, state="failed", error=err, failed_key=key, failed_job=jid, fails=fails)

    def _clear_job(self, a, rec, **extra):
        for k in JOB_FIELDS + ("job_parts", "job_views", "job_res"):
            rec.pop(k, None)
        rec.update(extra)
        L = ledger.current()
        L.set_step(a.uid, KEY, rec)
        L.save()

    def _release(self, a, jid, s, ikey, params, rec):
        L = ledger.current()
        meta, views = rec.get("job_parts") or [], rec.get("job_views") or []
        files, frames = {}, {}
        for v in views:
            if v["name"] not in s["outputs"]:
                worker.mark(jid, "failed", f"{v['name']} missing")
                self._fail(a, rec, jid, f"job {jid}: view {v['name']} missing")
                return f"failed: job {jid}: view {v['name']} missing"
            path = worker.output_path(s, v["name"])
            files[v["name"]] = L.store.put_file(path)
            frames[v["name"]] = bakecompare.load(path)
        counted = {i for i, m in enumerate(meta) if m["count"]}
        st = bakecompare.stats(frames, counted)
        islands = {f"{meta[p]['uid']}#{k}": v for (p, k), v in sorted(st.items())}
        dev = sum(1 for v in islands.values() if v["px"] and v["dev"] / v["px"] >= 0.03)
        line = f"{len(islands)} islands in {len(views)} views at {rec.get('job_res')} px" + \
            (f", {dev} deviating" if dev else "")
        new = {"state": "done", "input_key": ikey, "params": params, "version": self.version, "summary": line,
               "files": files, "job_done": jid,
               "data": {"islands": islands, "files": files, "parts": [m["uid"] for m in meta], "views": views,
                        "res": rec.get("job_res"), "job": jid, "test": rec.get("job_test") or {}},
               "output_digest": facets.combine(*[files[k] for k in sorted(files)])}
        worker.mark(jid, "done")
        L.set_step(a.uid, KEY, new)
        L.save()
        return line


def refresh(a, budget_s=None):
    """Bring the comparison up to date when the bake is done (vb.qa); -> step names whose checks must wait."""
    if status.state(a, "bake") not in step.SATISFIED:
        return set()
    rec = ledger.current().step(a.uid, KEY) or {}
    if status.state(a, KEY) == "done" and not (rec.get("data") or {}).get("test"):
        return set()
    line = step.run(KEY, a, budget_s=QA_BUDGET_S if budget_s is None else budget_s)
    return {KEY} if (" queued" in line or " running" in line) and "job " in line else set()

