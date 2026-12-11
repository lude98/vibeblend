"""engine_verify (on request): import the published export into a persistent test project of the engine and check
the metadata (meta), the game material in the render (material, light-difference comparison against Blender
references) and the imported textures and tangents one channel at a time through a substitute unlit material
(channels: BaseColor, world normal, roughness, metallic, AO against Blender's passes; see chancheck). An asset is
fully verified for an engine and renderer when all three pass. Keys: engine_verify/<engine>.

One background job per call in the bake worker: Blender reference renders (Cycles), the engine run on the hidden
desktop, the comparison. While the user runs a fullscreen app nothing renders: material is skipped, meta runs.
The result goes to the ledger and into the export's manifest entry ("verify", bound to the export digest)."""
import contextlib
import json
import os

import bpy
import numpy as np

from ... import guard
from .. import facets, ledger, lightcheck, step, texset, worker
from ..engines import hosts
from ..worker_main import read_json, write_json
from .export import digest, read_manifest

CHECK_VERSION = 3  # 2: channel passes, 3: the 'spec' light (gloss)
DEFAULT_BUDGET_S = 25.0
ENGINES = ("unreal", "godot")
RENDERERS = {"unreal": ["deferred"], "godot": ["forward_plus", "mobile"]}
ENV_KEYS = ("VIBEBLEND_UE", "VIBEBLEND_GODOT", "VIBEBLEND_ENGINE_HOME", "VIBEBLEND_TEST_BUSY")
JOB_FIELDS = ("job", "job_key", "job_test")


@contextlib.contextmanager
def _rig_at_rest(a):
    """The Blender references show a jointed prop in its rest pose (the engine imports the bind pose): the asset's rig
    sits in REST while the job's input is written, then in the pose it had."""
    arm = bpy.data.objects.get(f"SKEL_{a.name}")
    keep = arm.data.pose_position if arm is not None and arm.type == "ARMATURE" else None
    if keep is not None:
        arm.data.pose_position = "REST"
    try:
        yield
    finally:
        if keep is not None:
            arm.data.pose_position = keep


def _engine(a, call):
    return call.get("engine") or a.config.get("engine") or "unreal"


def _export(a, engine):
    return (ledger.current().step(a.uid, f"export/{engine}") or {}).get("data") or {}


def renderers(engine, params, fake=None):
    if fake:
        return ["default"]
    return list(params.get("renderers") or RENDERERS[engine]) if engine == "godot" else RENDERERS[engine]


def _status_word(st, why=None):
    return f"{st} ({why})" if st == "skipped" and why else st


def _per_renderer(states, why):
    """'pass' for one renderer (or all skipped alike), else 'forward_plus pass mobile fail'."""
    if isinstance(states, str):  # results from before the channel passes
        return states
    if not states:
        return "not_run"
    words = {r: _status_word(st, why.get(r)) for r, st in states.items()}
    if len(words) == 1 or len(set(words.values())) == 1 and next(iter(states.values())) == "skipped":
        return next(iter(words.values()))
    return " ".join(f"{r} {w}" for r, w in words.items())


def summary_line(engine, res):
    m = _per_renderer(res["material"], res["why"].get("material") or {})
    c = _per_renderer(res["channels"], {})  # the why of channels goes to vb.status, not into the line
    why = (res["why"].get("meta") or "")[:400]
    # a failed or warned meta check names its findings: the line is all a caller sees
    meta = f"{res['meta']} ({why})" if res["meta"] in ("fail", "warn") and why else _status_word(res["meta"], why)
    return f"{engine} meta {meta}, material {m}, channels {c}"


def _states(v):
    return list(v.values()) if isinstance(v, dict) else [v]


def overall(states):
    return "fail" if "fail" in states else ("pass" if "pass" in states else ("skipped" if states else "not_run"))


def _see_through(mat):
    """Alpha blend or mask (texset wires the BaseColor's alpha into the BSDF's Alpha): the references render it
    opaque, so its pixels are left out of the material and channel comparisons."""
    if getattr(mat, "surface_render_method", "DITHERED") == "BLENDED":
        return True
    nt = mat.node_tree
    return bool(nt) and any(n.type == "BSDF_PRINCIPLED" and n.inputs["Alpha"].is_linked for n in nt.nodes)


@step.register
class EngineVerify(step.Step):
    name = "engine_verify"
    version = 1
    order = 100
    params = {"render_px": 256, "samples": 32, "renderers": None}  # not "res": that is the texture size

    def keys(self, a):
        found = {k.split("/", 1)[1] for k in ledger.current().asset(a.uid)["steps"] if k.startswith("engine_verify/")}
        return [f"engine_verify/{e}" for e in sorted(found)] or [f"engine_verify/{a.config.get('engine') or 'unreal'}"]

    def key_for(self, a, engine, params, version):
        """Export digest and folder, the export's state, the engine version, the parameters, CHECK_VERSION."""
        from .. import status
        d = _export(a, engine)
        return facets.combine(self.name, CHECK_VERSION, engine, status.state(a, f"export/{engine}"),
                              digest(d.get("files") or {}), os.path.normcase(os.path.abspath(d.get("out") or ".")),
                              version, json.dumps({k: params.get(k) for k in sorted(self.params)}, sort_keys=True),
                              *(("nanite",) if d.get("nanite") else ()))

    def input_key(self, ctx):  # vb.status: the engine version of the last run (no engine search on every status)
        engine = ctx.key.split("/", 1)[1]
        data = ctx.rec.get("data") or {}
        return self.key_for(ctx.asset, engine, ctx.params, data.get("engine_key") or data.get("engine_version", "-"))

    # run ---------------------------------------------------------------------------------------------------
    def run_all(self, a, force, dry_run, call):
        from .. import status
        L = ledger.current()
        engine = _engine(a, call)
        if engine not in ENGINES:
            return f"unknown engine {engine!r} (unreal, godot)"
        key = f"engine_verify/{engine}"
        rec = dict(L.step(a.uid, key) or {})
        jid = rec.get("job")
        active = bool(jid) and worker.status(jid)["state"] in worker.ACTIVE
        ex = status.state(a, f"export/{engine}")
        if ex != "done":
            if active:
                worker.cancel(jid)
                self._clear_job(a, key, rec)
            return f"needs export/{engine} ({ex})"
        params, _ = step.resolve_params(self, a, call)
        test = {k: call[k] for k in ("fake", "faults") if call.get(k)}
        if test.get("fake"):
            info = {"version": "fake"}
        else:
            with guard.trusted():    # looks for the engine on disk, may run it for its version
                info = hosts.find_unreal() if engine == "unreal" else hosts.find_godot()
            if info is None:
                msg = f"{engine} not found (set VIBEBLEND_{'UE' if engine == 'unreal' else 'GODOT'})"
                L.set_step(a.uid, key, dict(rec, state="failed", error=msg))
                return msg
        ikey = self.key_for(a, engine, params, info["version"])
        if (rec.get("state") == "done" and rec.get("input_key") == ikey and not force and not active
                and (rec.get("data") or {}).get("test", {}) == test
                and not (rec.get("data") or {}).get("busy")):  # skipped while the user was busy: still open
            return "unchanged"
        if dry_run:
            return f"would verify {engine}"
        job_key = facets.combine(ikey, json.dumps(test, sort_keys=True))
        if active and rec.get("job_key") != job_key:  # read-only job with other inputs: replace it
            worker.cancel(jid)
            active = False
        if not active:
            try:
                with _rig_at_rest(a):
                    payload, objs = self._payload(a, engine, info, params, test)
                    jid = worker.submit("engine_verify", payload, objs, a.uid, job_key, "read")
            except ValueError as e:
                L.set_step(a.uid, key, dict(rec, state="failed", error=str(e)))
                return f"{engine} failed: {e}"
            step._persist_call_params(a, self, call)
            rec.update(job=jid, job_key=job_key, job_test=test)
            L.set_step(a.uid, key, rec)
            L.save()
        budget = call.get("budget_s")
        s = worker.wait(jid, DEFAULT_BUDGET_S if budget is None else float(budget))
        if s["state"] in ("queued", "running"):
            return worker.line(s)
        if s["state"] != "ready":
            err = s.get("error") or s["state"]
            for pre in ("RuntimeError: ", "EngineMissing: "):
                err = err[len(pre):] if err.startswith(pre) else err
            self._clear_job(a, key, rec, state="failed", error=err)
            return f"{engine} failed: {err}"
        return self._release(a, key, engine, jid, s, ikey, params, rec)

    def _payload(self, a, engine, info, params, test):
        d = _export(a, engine)
        meshes, objs, mats, alpha, lo, hi = [], set(), {}, [], None, None
        for m in (d.get("meshes") or {}).values():
            sm = bpy.data.objects.get(m["name"])
            if sm is None or sm.type != "MESH":
                raise ValueError(f"needs merge ({m['name']} is missing)")
            objs.add(sm)
            inst = np.array(m["install"], dtype=np.float64).reshape(4, 4)
            co = np.empty(len(sm.data.vertices) * 3, dtype=np.float64)
            sm.data.vertices.foreach_get("co", co)
            w = co.reshape(-1, 3) @ inst[:3, :3].T + inst[:3, 3]
            if len(w):
                lo = w.min(0) if lo is None else np.minimum(lo, w.min(0))
                hi = w.max(0) if hi is None else np.maximum(hi, w.max(0))
            meshes.append({"name": sm.name, "install": m["install"]})
            for s in sm.material_slots:
                if s.material is None or s.material.name in mats:
                    continue
                maps = {}
                for n in s.material.node_tree.nodes if s.material.node_tree else []:
                    if n.type == "TEX_IMAGE" and n.image is not None and n.label in texset.MAPS:
                        path = bpy.path.abspath(n.image.filepath)  # UDIM: <UDIM> in it (the worker loads the tiles)
                        for p in ([path.replace("<UDIM>", str(t.number)) for t in n.image.tiles]
                                  if n.image.source == "TILED" else [path]):
                            if not os.path.isfile(p):
                                raise ValueError(f"texture file missing: {p}")
                        maps[n.label] = path
                mats[s.material.name] = maps
                if _see_through(s.material):
                    alpha.append(s.material.name)
        if lo is None:
            raise ValueError("needs export (no meshes)")
        env = {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)}
        skeletal_unreal = engine == "unreal" and bool(d.get("skeleton"))
        payload = {"engine": engine, "engine_info": None if test.get("fake") else info, "fake": test.get("fake"),
                   "faults": list(test.get("faults") or []), "export_dir": d["out"], "asset": a.name,
                   "asset_uid": a.uid, "meshes": meshes, "materials": mats, "alpha_mats": sorted(alpha),
                   # ue_verify.py renders static meshes only: a skeletal Unreal run is meta only
                   "views": [] if skeletal_unreal else lightcheck.views(lo.tolist(), hi.tolist()),
                   "res": int(params["render_px"]),
                   "samples": int(params["samples"]), "renderers": renderers(engine, params, test.get("fake")),
                   "channels": True, "env": env, "meta_only": skeletal_unreal}
        return payload, objs

    def _clear_job(self, a, key, rec, **extra):
        for k in JOB_FIELDS:
            rec.pop(k, None)
        rec.update(extra)
        L = ledger.current()
        L.set_step(a.uid, key, rec)
        L.save()

    def _release(self, a, key, engine, jid, s, ikey, params, rec):
        L = ledger.current()
        o = s["outputs"].get("result")
        res = read_json(worker.output_path(s, "result")) if o else None
        if not res:
            worker.mark(jid, "failed", "result missing")
            self._clear_job(a, key, rec, state="failed", error=f"job {jid}: result missing")
            return f"{engine} failed: job {jid}: result missing"
        test = rec.get("job_test") or {}
        line = summary_line(engine, res)
        d = _export(a, engine)
        dig = digest(d.get("files") or {})
        self._manifest(a, engine, d, dig, res)
        h = L.store.put_file(worker.output_path(s, "result"))
        failed = "fail" in (res["meta"], overall(_states(res["material"])), overall(_states(res["channels"])))
        new = {"state": "failed" if failed else "done", "input_key": ikey, "params": params,
               "version": self.version, "summary": line, "files": {"result": h}, "job_done": jid,
               "data": {"engine_version": res["engine_version"], "test": test, "for": dig, "meta": res["meta"],
                        "material": res["material"], "channels": res["channels"], "why": res["why"],
                        "busy": res.get("busy"),
                        "engine_key": res.get("engine_key")},
               "output_digest": facets.combine(h)}
        if failed:
            new["error"] = line
        worker.mark(jid, "done")
        L.set_step(a.uid, key, new)
        L.save()
        return line

    def _manifest(self, a, engine, d, dig, res):
        """The export's manifest entry gets the result, only while the folder still holds the files checked."""
        path = os.path.join(d.get("out") or "", "manifest.json")
        if not os.path.isfile(path):
            return
        man = read_manifest(path)
        e = man["exports"].get(f"{engine}/{a.uid}")
        if not e or (e.get("export") or {}).get("digest") != dig:
            return
        e["verify"] = {"for": dig, "engine": res["engine_version"], "meta": res["meta"], "material": res["material"],
                       "channels": res["channels"], "why": res["why"]}
        e.setdefault("checks", {}).update(meta=res["meta"], material=overall(_states(res["material"])),
                                          channels=overall(_states(res["channels"])))
        write_json(path, man)
