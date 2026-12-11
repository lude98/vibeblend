"""bake: texture maps in the bake worker (spec sections 10 and 18), one ledger key per bake unit (bakemaps).

Unit keys (bake/<map>/<part uid>, AO per rigid group bake/ao/<group>) hold a buffer and its UV coverage mask in the
store; compose keys (bake/<map>, bake/<map>@<texset>) join them into T_<Asset>[_<set>]_<Image> (first buffer wins,
conflicts counted, padding once at the target resolution). A unit's input is only what it bakes from: moving
another rigid group (the lid opening) changes no body unit. One background job per run bakes all stale units (one
writing job per asset); a later call with the same inputs resumes it, and its results are released only while the
inputs are still the ones the job started from. Maps dropped from maps= lose their keys and images."""
import colorsys
import json
import os
import shutil
import tempfile
import zlib

import numpy as np

import bpy

from .. import bakemaps, delight, facets, ids, ledger, profile, raster, step, texset, txn, worker
from ..worker_main import file_hash

DEFAULT_BUDGET_S = 25.0  # below the bridge timeout; the job keeps running after it
JOBKEY = "bake/job"      # the active job of the asset (not a state key)
JOB_FIELDS = ("job", "job_key", "job_units")
MATERIAL_MAPS = ("basecolor", "metallic", "roughness")  # baked from the materials' Principled inputs
# unit files per UDIM tile k: t<k>.img, t<k>.mask, and t<k>.hit for pair normals (where a ray found the high)


def _plan(a):
    return (ledger.current().step(a.uid, "plan") or {}).get("data") or {}


def _bake_objects(a):
    return {o["vb_part"]: o for o in a.generated() if o.get("vb_part") and o.name.endswith("_bake")}


def _uv(a, t="main"):
    return (((ledger.current().step(a.uid, "unwrap") or {}).get("data") or {}).get("uv") or {}).get(t) or {}


def _res(a, t="main"):
    return tuple(_uv(a, t).get("res") or (2048, 2048))  # the resolution unwrap reached for the texture set


def tiles_of(a, t="main"):
    """UDIM tiles of the texture set's layout (1: a single 0-1 tile)."""
    return int(_uv(a, t).get("tiles") or 1)


def _part_tile(o):
    """UDIM tile of a bake mesh: floor of its smallest u (unwrap keeps every island inside one tile)."""
    uv = o.data.uv_layers.get("UVMap")
    if uv is None or not len(uv.data):
        return 0
    arr = np.empty(len(uv.data) * 2, dtype=np.float32)
    uv.data.foreach_get("uv", arr)
    return int(np.floor(arr[0::2].min() + 1e-6))


def tile_image(base, k, n):
    return base if n == 1 else f"{base}.{1001 + k}"


def _distance(explicit, objs):
    """AO / thickness ray length: explicit, else 10% of the largest part (mesh bounds: scale is applied)."""
    if explicit:
        return float(explicit)
    diag = 0.0
    for o in objs:
        co = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
        o.data.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        if len(co):
            diag = max(diag, float(np.linalg.norm(co.max(axis=0) - co.min(axis=0))))
    return round(0.1 * diag, 4) or 0.1


def _box(objs):
    """World bounds of the bake meshes in installed position (position map space), rounded for stable keys."""
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for o in objs:
        co = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
        o.data.vertices.foreach_get("co", co)
        if not len(co):
            continue
        mw = np.array(o.matrix_world, dtype=np.float64)
        w = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
        lo, hi = np.minimum(lo, w.min(axis=0)), np.maximum(hi, w.max(axis=0))
    if not np.isfinite(lo).all():
        return [0.0] * 3, [1.0] * 3
    return [round(float(x), 5) + 0.0 for x in lo], [round(float(x), 5) + 0.0 for x in hi]


def id_color(name):
    """ID colour of a material (or part) name: hue from crc32, saturation 0.65, value 0.9 (display values);
    returned linear for the emission bake, the sRGB image stores the display values again."""
    h = (zlib.crc32(name.encode("utf-8")) % 3600) / 3600.0
    rgb = colorsys.hsv_to_rgb(h, 0.65, 0.9)
    return [round(float(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4), 6) for c in rgb]


def _rel(m):
    return [round(v, 5) + 0.0 for row in m for v in row]  # + 0.0 turns -0.0 into 0.0


def safe(key):
    return key.replace("/", ".").replace(":", "~").replace("@", "+")


@step.register
class Bake(step.Step):
    name = "bake"
    version = 7  # 3: curvature sign from local AO over the true face; 4: averaged rays fill what straight ones miss;
    # 5: normals from back faces of the high take the low's own; 6: AO 64 samples, curvature 8 and its sign only
    # along edges, thickness of self units at 1x with 16 x ss^2 samples, pixels the bake leaves out are not black;
    # 7: curvature of bevel faces against their nearest original face (bakers.flat_normals)
    pipeline = True
    order = 70
    after = ("plan", "freeze", "unwrap")
    # samples (AO): above 64 (Cycles' adaptive minimum at its default threshold) every pixel of an AO bake stopped
    # at its first convergence check (80 samples: 128, 256 and 512 baked the same); 64 was no noisier against a 4x
    # reference
    params = {"maps": None, "samples": 64, "margin_px": None, "ao_distance": None, "supersample": None,
              "thickness_distance": None, "curvature_px": 2.0, "cage": None, "delight": None}

    def _maps(self, a, params=None):
        if params is None:
            params = step.resolve_params(self, a)[0]
        try:
            return bakemaps.resolve_maps(params.get("maps"))
        except ValueError:
            return bakemaps.DEFAULT

    def keys(self, a):
        return bakemaps.keys(_plan(a), self._maps(a))

    @staticmethod
    def status_group(key):
        return key.split("/")[1].partition("@")[0]

    @staticmethod
    def samples(spec, params):
        return int(params["samples"]) if spec.samples is None else int(spec.samples)

    def sampling(self, u, res, params):
        """(supersampling factor, samples) the unit bakes with (bakemaps.sampling)."""
        return bakemaps.sampling(u.map, u.way, bakemaps.supersample(res, params["supersample"]),
                                 self.samples(bakemaps.MAPS[u.map], params))

    # input keys --------------------------------------------------------------------------------------------
    def pair(self, a, u, params, bake):
        return self.pair_of(a, u.parts[0], params, bake, color=u.map in MATERIAL_MAPS)

    @staticmethod
    def pair_parts(a, u):
        """Highlow parts whose highs this unit reads: the pair itself, or the highlow members of an AO group."""
        if u.way == "pair":
            return [u.parts[0]]
        if u.map != "ao":
            return []
        parts = _plan(a).get("parts", {})
        return [p for p in u.parts if parts.get(p, {}).get("workflow") == "highlow"]

    def pair_of(self, a, p, params, bake, color=False):
        """(highs, cage object, extrusion) of a highlow part: cage= (number or {part name: number}) beats the
        automatic extrusion; an authored <Part>_cage is used as cage object. color=True: the highs of the material
        maps (the untouched import of an intake part). An intake part's automatic cage uses bakemaps.CAGE_Q and is
        measured on the cleaned high for every map (the colour unit shares the surface, minus fragments and spikes)."""
        highs = bakemaps.high_objects(a, p, color)
        rec = _plan(a).get("parts", {}).get(p, {})
        cage_obj = ids.find(rec["cage"]) if rec.get("cage") else None
        c = params["cage"]
        if isinstance(c, dict):
            c = c.get(ledger.current().names.get(p, p))
        if c:
            ext = round(float(c), 6)
        else:
            measured = bakemaps.high_objects(a, p) if color else highs
            ext = (bakemaps.auto_cage(bake[p], measured, bakemaps.cage_quantile(a, p))
                   if highs and measured and p in bake else 0.01)
        return highs, cage_obj, ext

    def unit_params(self, a, u, params, bake):
        out = self._map_params(a, u, params, bake)
        if u.way == "pair":
            highs, cage_obj, ext = self.pair(a, u, params, bake)
            out.update(highs=[h.name for h in highs], cage_object=cage_obj.name if cage_obj else None, extrusion=ext)
            if u.map == "id":
                out["colors"] = [[id_color(m.name) for m in h.data.materials if m is not None] or [id_color(h.name)]
                                 for h in highs]
        return out

    def _map_params(self, a, u, params, bake):
        if u.map == "ao":
            out = {"distance": _distance(params["ao_distance"], bake.values())}
            pairs = []
            for p in self.pair_parts(a, u):
                highs, cage_obj, ext = self.pair_of(a, p, params, bake)
                pairs.append({"low": bake[p].name, "highs": [h.name for h in highs], "extrusion": ext,
                              "cage_object": cage_obj.name if cage_obj else None})
            if pairs:
                out["pairs"] = pairs
            return out
        if u.map == "thickness":
            return {"distance": _distance(params["thickness_distance"], bake.values())}
        if u.map == "position":
            lo, hi = _box(bake.values())
            return {"lo": lo, "hi": hi}
        if u.map == "height":  # positions are encoded over the part's box with room around it (emission stays > 0)
            lo, hi = _box([bake[p] for p in u.parts])
            pad = round(max(max(h - l for l, h in zip(lo, hi)), 0.1), 5)
            return {"lo": [round(x - pad, 5) for x in lo], "hi": [round(x + pad, 5) for x in hi],
                    "span": bakemaps.HEIGHT_SPAN_M}
        if u.map == "id":
            cols = []
            for p in u.parts:
                o = bake[p]
                names = [m.name for m in o.data.materials if m is not None] or [ledger.current().names.get(p, p)]
                cols.append([id_color(n) for n in names])
            return {"colors": cols}
        if u.map == "curvature":
            density = _uv(a, u.texset).get("density") or 0
            return {"radius": round(float(params["curvature_px"]) / density, 6) if density else 0.01}
        if u.map == "normal" and u.way == "self":  # bevelbake: the radius hardsurface recorded for the part
            hs = ((ledger.current().step(a.uid, "hardsurface") or {}).get("data") or {}).get("bevel") or {}
            return {"radius": float(hs.get(u.parts[0]) or 0.002)}
        return {}

    def unit_key(self, a, u, params, bake=None):
        bake = _bake_objects(a) if bake is None else bake
        objs = [bake.get(p) for p in u.parts]
        if not objs or any(o is None for o in objs):
            return "missing"
        res = _res(a, u.texset)
        pieces = [self.name, self.version, "%d.%d" % tuple(bpy.app.version[:2]), u.map, u.way, json.dumps(list(res)),
                  *self.sampling(u, res, params), json.dumps(self.unit_params(a, u, params, bake), sort_keys=True)]
        ref = objs[0].matrix_world.inverted()
        for o in objs:
            pieces += [facets.geometry(o.data), facets.uv_layout(o.data, "UVMap"), json.dumps(_rel(ref @ o.matrix_world))]
            if u.map in MATERIAL_MAPS and u.way != "pair":  # baked from the bake mesh's own materials
                pieces += [facets.material(m) if m else "-" for m in o.data.materials]
        if u.map == "position":
            pieces += [json.dumps(_rel(o.matrix_world)) for o in objs]
        for p in self.pair_parts(a, u):  # highs, floaters and cages, placed relative to the unit
            highs, cage_obj, _e = self.pair_of(a, p, params, bake, color=u.map in MATERIAL_MAPS)
            for o in highs + ([cage_obj] if cage_obj else []):
                pieces += [o.name, facets.geometry(o.data), facets.modifiers(o), json.dumps(_rel(ref @ o.matrix_world))]
                if u.map == "id":
                    pieces += [m.name if m else "-" for m in o.data.materials]
                if u.map in MATERIAL_MAPS:
                    pieces += [facets.material(m) if m else "-" for m in o.data.materials]
        return facets.combine(*pieces)

    @staticmethod
    def _fits_light(a, m, params):
        """The compose of the base colour fits the baked-in light when delight is set, and for an intake asset also
        with delight=None (strength 0: the fit stays on record for intake.light)."""
        from .. import intake
        return m == "basecolor" and (params.get("delight") is not None or intake.is_intake(a))

    def compose_key(self, a, m, t, params, maps):
        L = ledger.current()
        plan = _plan(a)
        digs = [(L.step(a.uid, u.key) or {}).get("output_digest", "-")
                for u in bakemaps.units(plan, maps) if u.map == m and u.texset == t]
        bake = _bake_objects(a)
        flat = [facets.uv_layout(bake[p].data, "UVMap") if p in bake else p + ":missing"
                for p in bakemaps.uncovered(plan, maps, m, t)]
        extra = []
        if self._fits_light(a, m, params):  # the light fit reads the AO units too
            extra = ["delight", json.dumps(params["delight"]),
                     *[(L.step(a.uid, u.key) or {}).get("output_digest", "-")
                       for u in bakemaps.units(plan, maps) if u.map == "ao" and u.texset == t]]
        return facets.combine(self.name, self.version, "compose", m, t, json.dumps(list(_res(a, t))),
                              params["margin_px"], *digs, "flat", *flat, *extra)

    def input_key(self, ctx):
        maps = self._maps(ctx.asset, ctx.params)
        bits = ctx.key.split("/")
        if len(bits) == 2:
            m, _, t = bits[1].partition("@")
            return self.compose_key(ctx.asset, m, t or "main", ctx.params, maps)
        for u in bakemaps.units(_plan(ctx.asset), maps):
            if u.key == ctx.key:
                return self.unit_key(ctx.asset, u, ctx.params)
        return "missing"

    # run ---------------------------------------------------------------------------------------------------
    def run_all(self, a, force, dry_run, call):
        from .. import status
        L = ledger.current()
        jrec = dict(L.step(a.uid, JOBKEY) or {})
        jid = jrec.get("job")
        active = bool(jid) and worker.status(jid)["state"] in worker.ACTIVE
        for up in self.after:
            s = status.state(a, up)
            if s not in step.SATISFIED:
                if active:
                    return self._conflict(a, jid, jrec, f"{up} became {s} while the job ran")
                return f"needs {up} ({s})"
        params, _ = step.resolve_params(self, a, call)
        try:
            maps = bakemaps.resolve_maps(params["maps"])
        except ValueError as e:
            return str(e)
        dl = params.get("delight")
        if not (dl is None or dl == "auto" or (isinstance(dl, (int, float)) and not isinstance(dl, bool)
                                               and 0.0 <= dl <= 1.0)):
            return "delight must be None, 'auto' or a number 0..1"
        if not dry_run:
            step._persist_call_params(a, self, call)  # maps= etc. stay; a later call without them resumes the job
        plan = _plan(a)
        bake = _bake_objects(a)
        missing = [L.names.get(u, u) for u in plan.get("parts", {}) if u not in bake]
        if missing:
            return f"needs freeze (no bake mesh for {', '.join(missing)})"
        us = bakemaps.units(plan, maps)
        if any(self.pair_parts(a, u) for u in us):  # projections read the highs highpoly built or registered
            s = status.state(a, "highpoly")
            if s not in step.SATISFIED:
                if active:
                    return self._conflict(a, jid, jrec, f"highpoly became {s} while the job ran")
                return f"needs highpoly ({s})"
        nohigh = sorted({L.names.get(p, p) for u in us for p in self.pair_parts(a, u)
                         if not bakemaps.high_objects(a, p)})
        if nohigh:
            return f"needs highpoly (no high for {', '.join(nohigh)})"
        for u in us:
            if u.way == "pair" and u.map == "normal":
                _h, cage_obj, _e = self.pair(a, u, params, bake)
                low = bake.get(u.parts[0])
                if cage_obj is not None and low is not None:
                    n = sum(len(p.vertices) - 2 for p in cage_obj.data.polygons)
                    if n != len(low.data.polygons):
                        return (f"failed: cage {cage_obj.name} has {n} triangles, its low {len(low.data.polygons)}; "
                                "a cage is an inflated copy of the part (same faces)")
        ikeys = {u.key: self.unit_key(a, u, params, bake) for u in us}

        def fresh(u):
            r = L.step(a.uid, u.key) or {}
            return (r.get("state") == "done" and r.get("input_key") == ikeys[u.key]
                    and all(L.store.path(h) for h in r.get("files", {}).values()))

        if active:  # the job's own units decide, not this call's force: a forced job resumes without force
            by_key = {u.key: u for u in us}
            ju = jrec.get("job_units") or []
            same = bool(ju) and all(k in by_key for k in ju) and \
                jrec.get("job_key") == facets.combine(*(f"{k}={ikeys[k]}" for k in ju))
            if not same:
                return self._conflict(a, jid, jrec, "inputs changed while the job ran")
            stale = [by_key[k] for k in ju]
        else:
            stale = [u for u in us if force or not fresh(u)]
        job_key = facets.combine(*(f"{u.key}={ikeys[u.key]}" for u in stale)) if stale else None
        retired = self._retire(a, plan, maps) if not active and not dry_run else []
        if not stale:
            todo = [mt for mt in self._composes(plan, maps) if force or not self._compose_fresh(a, *mt, params, maps)]
            if not todo and not retired:
                return "unchanged"
            if dry_run:
                return "would compose " + ", ".join(m for m, _t in todo)
            return self._compose_all(a, plan, maps, us, params, None, todo, retired=retired)
        if dry_run:
            return "would bake " + ", ".join(sorted({u.map for u in stale}))
        if not active:
            payload = {"units": [self._payload(a, u, params, bake) for u in stale]}
            send = {bake[p] for u in stale for p in u.parts}
            for u in stale:
                for p in self.pair_parts(a, u):
                    highs, cage_obj, _e = self.pair_of(a, p, params, bake, color=u.map in MATERIAL_MAPS)
                    send |= set(highs) | ({cage_obj} if cage_obj else set())
            try:
                jid = worker.submit("maps", payload, send, a.uid, job_key, "step")
            except worker.JobConflict as e:
                return str(e)
            jrec.update(job=jid, job_key=job_key, job_units=[u.key for u in stale])
            L.set_step(a.uid, JOBKEY, jrec)
            L.save()
        budget = call.get("budget_s")
        s = worker.wait(jid, DEFAULT_BUDGET_S if budget is None else float(budget))
        if s["state"] in ("queued", "running"):
            return worker.line(s)
        if s["state"] != "ready":
            self._clear_job(a, jrec)
            return worker.line(s)
        return self._release(a, jid, s, ikeys, params, jrec, plan, maps, us)

    def unit_tiles(self, a, u, bake):
        if tiles_of(a, u.texset) == 1:
            return [0]
        return sorted({_part_tile(bake[p]) for p in u.parts})

    def _payload(self, a, u, params, bake):
        res = _res(a, u.texset)
        ss, samples = self.sampling(u, res, params)
        return {"key": u.key, "safe": safe(u.key), "map": u.map, "way": u.way, "tiles": self.unit_tiles(a, u, bake),
                "objects": [bake[p].name for p in u.parts], "res": list(res), "ss": ss, "samples": samples,
                "params": self.unit_params(a, u, params, bake)}

    def _composes(self, plan, maps):
        return [(k.split("/")[1].partition("@")[0], k.split("@")[1] if "@" in k else "main")
                for k in bakemaps.keys(plan, maps) if k.count("/") == 1]

    def _compose_fresh(self, a, m, t, params, maps):
        rec = ledger.current().step(a.uid, bakemaps.compose_key(m, t)) or {}
        base, n = texset.image_name(a, t, bakemaps.MAPS[m].image), tiles_of(a, t)
        return (rec.get("state") == "done" and rec.get("input_key") == self.compose_key(a, m, t, params, maps)
                and all(bpy.data.images.get(tile_image(base, k, n)) is not None for k in range(n)))

    def _retire(self, a, plan, maps):
        """Keys of maps (or parts, groups) that no longer exist: drop the records and their images. Returns the
        maps no longer baked at all."""
        L = ledger.current()
        current = set(bakemaps.keys(plan, maps)) | {JOBKEY}
        gone = [k for k in L.asset(a.uid)["steps"] if k.startswith("bake/") and k not in current]
        for k in gone:
            for name in (L.step(a.uid, k) or {}).get("files", {}):
                img = bpy.data.images.get(name)
                if img is not None and img.get("vb_gen"):
                    bpy.data.images.remove(img)
            L.drop_step(a.uid, k)
        if gone:
            L.save()
        return sorted({k.split("/")[1].partition("@")[0] for k in gone} - set(maps))

    def _clear_job(self, a, jrec):
        for k in JOB_FIELDS:
            jrec.pop(k, None)
        L = ledger.current()
        L.set_step(a.uid, JOBKEY, jrec)
        L.save()

    def _conflict(self, a, jid, jrec, why):
        worker.cancel(jid)
        worker.mark(jid, "conflict", why)
        L = ledger.current()
        for k in jrec.get("job_units", []):
            rec = L.step(a.uid, k) or {}
            L.set_step(a.uid, k, dict(rec, state="conflict", error=f"job {jid}: {why}"))
        self._clear_job(a, jrec)
        return f"conflict: {why}; job {jid} discarded, nothing released. Run the changed steps, then bake again"

    def _release(self, a, jid, s, ikeys, params, jrec, plan, maps, us):
        """Register the job's files (hash-checked) per unit, then compose. Runs once per job: afterwards the
        job is 'done' and the unit keys are fresh."""
        L = ledger.current()
        info = s.get("info") or {}
        by_key = {u.key: u for u in us}
        baked = jrec.get("job_units", [])
        bake = _bake_objects(a)
        for k in baked:
            files = {}
            u = by_key.get(k)
            hit = u is not None and u.way == "pair" and u.map == "normal"
            tiles = self.unit_tiles(a, u, bake) if u is not None and all(p in bake for p in u.parts) else [0]
            kinds = ("img", "mask") + (("hit",) if hit else ())
            for suffix in [f"t{t}.{x}" for t in tiles for x in kinds]:
                name = f"{safe(k)}.{suffix}"
                o = s["outputs"].get(name)
                path = worker.output_path(s, name) if o else None
                if o is None or not os.path.exists(path) or file_hash(path) != o["hash"]:
                    worker.mark(jid, "failed", f"output {name} missing or changed")
                    self._clear_job(a, jrec)
                    return f"job {jid} failed: output {name} missing or changed"
                files[suffix] = L.store.put_file(path)
            res = _res(a, u.texset if u else "main")
            rec = {"state": "done", "input_key": ikeys.get(k), "files": files, "params": params, "version": self.version,
                   "job": jid, "time": info.get("seconds"), "tiles": tiles,
                   "output_digest": facets.combine(*(files[f"t{t}.{x}"] for t in tiles for x in ("img", "mask"))),
                   "summary": f"{k.split('/')[1]} {res[0]}x{res[1]}, {info.get('backend', '?')}"}
            if u is not None and all(p in bake for p in u.parts):
                rec["unit"] = self.unit_params(a, u, params, bake)
            if hit:
                miss = cov = 0
                for t in tiles:
                    mask = raster.load(L.store.path(files[f"t{t}.mask"]))[..., 0] > 0.5
                    got = raster.load(L.store.path(files[f"t{t}.hit"]))[..., 0] > 0.5
                    miss, cov = miss + int((mask & ~got).sum()), cov + int(mask.sum())
                rec["miss"] = [miss, cov]
            L.set_step(a.uid, k, rec)
        worker.mark(jid, "done")
        self._clear_job(a, jrec)
        todo = [mt for mt in self._composes(plan, maps) if not self._compose_fresh(a, *mt, params, maps)]
        return self._compose_all(a, plan, maps, us, params, info, todo, len(baked))

    def _compose_all(self, a, plan, maps, us, params, info, todo, baked=None, retired=()):
        overlap = sum(self._compose(a, maps, us, m, t, params) for m, t in todo)
        res = _res(a, "main")
        groups = len({u.unit for u in us if u.map == "ao"})
        n = len({u.map for u in us})  # maps with an image (normal on midpoly only has none)
        pieces = [f"{n} map{'s' if n != 1 else ''}"]
        if groups:
            pieces.append(f"{groups} AO group{'s' if groups != 1 else ''}")
        pieces.append(f"{res[0]}x{res[1]} (ss {bakemaps.supersample(res, params['supersample'])})")
        if baked is not None and baked < len(us):
            pieces.append(f"{baked}/{len(us)} units baked")
        if info:
            pieces += [info.get("backend", "CPU"), f"{info.get('seconds', 0):.1f}s"]
        elif todo:
            pieces.append("composed")
        if any(u.way == "pair" and u.map == "normal" for u in us):
            ms = bakemaps.misses(a)
            cov = sum(c for _m, c in ms.values())
            pieces.append(f"miss {100.0 * sum(m for m, _c in ms.values()) / cov if cov else 0.0:.1f}%")
        if retired:
            pieces.append("dropped " + ", ".join(retired))
        if tiles_of(a, "main") > 1:
            pieces.append(f"{tiles_of(a, 'main')} UDIM tiles")
        line = ", ".join(pieces)
        if overlap:
            line += f" | warn: {overlap} px where units overlap in UV"
        return line

    def _compose(self, a, maps, us, m, t, params):
        """Join the units of map m in texture set t into its image (one per UDIM tile); returns the conflicting
        pixel count."""
        L = ledger.current()
        spec, res = bakemaps.MAPS[m], _res(a, t)
        fill = np.broadcast_to(np.asarray(spec.fill, dtype=np.float32), (spec.channels,))
        bake = _bake_objects(a)
        flat = [p for p in bakemaps.uncovered(_plan(a), maps, m, t) if p in bake]
        base, n = texset.image_name(a, t, spec.image), tiles_of(a, t)
        ck = bakemaps.compose_key(m, t)
        old = set((L.step(a.uid, ck) or {}).get("files", {}))
        conflicts, made, lit, fitted = 0, [], [], []
        light = self._fits_light(a, m, params) and "ao" in maps
        tmpd = tempfile.mkdtemp(prefix="vb_bake_")
        try:
            for k in range(n):
                bufs = []
                for u in us:
                    r = L.step(a.uid, u.key) if u.map == m and u.texset == t else None
                    if r and f"t{k}.img" in r.get("files", {}):
                        img = raster.load(L.store.path(r["files"][f"t{k}.img"]))[..., :spec.channels]
                        mask = raster.load(L.store.path(r["files"][f"t{k}.mask"]))[..., 0] > 0.5
                        bufs.append((img, mask))
                if flat:  # parts without a unit (midpoly for normal) keep the fill value; padding stays out
                    cover = np.zeros((res[1], res[0]), dtype=bool)
                    for p in flat:
                        cover |= raster.coverage(bake[p].data, res, "UVMap", tile=k)
                    bufs.append((np.broadcast_to(fill, (res[1], res[0], spec.channels)).copy(), cover))
                if not bufs:
                    bufs.append((np.broadcast_to(fill, (res[1], res[0], spec.channels)).copy(),
                                 np.zeros((res[1], res[0]), dtype=bool)))
                img, mask, c, cmask = raster.composite(bufs, conflict_mask=True)
                margin = profile.margin_px(params["margin_px"], res)
                name = tile_image(base, k, n)
                if light:  # baked-in light of an AI mesh: divide out ao ** k (delight.py) before the padding
                    ao, amask = self._ao_tile(L, a, us, t, k, res)
                    use = mask & amask
                    kk, rr, nn = delight.fit(img, ao, use)
                    s = delight.strength(params["delight"], kk, rr)
                    fitted.append({"k": round(kk, 3), "r": round(rr, 3), "applied": s, "n": nn})
                    if s > 0.0:
                        lit.append((name, self._padded(img, mask, margin, fill, tmpd, name + ".lit", spec)))
                        img = delight.remove(img, ao, use, kk, s)
                out = raster.dilate(img, mask, margin)
                grown = raster.dilate(mask.astype(np.float32), mask, margin) > 0.5
                out = np.where(grown[..., None], out, fill)
                if m == "normal":
                    v = out * 2.0 - 1.0
                    v /= np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)
                    out = v * 0.5 + 0.5
                path = raster.save(os.path.join(tmpd, name + ".png"), out[..., 0] if spec.channels == 1 else out,
                                   bits=spec.bits, srgb=spec.colorspace == "sRGB")
                cpath = raster.save(os.path.join(tmpd, name + ".conflict.png"), cmask.astype(np.float32)) if c else None
                made.append((name, path, cpath))
                conflicts += c
            with txn.begin(a, ck) as tx:
                for name, path, _c in made:
                    tx.new_image_file(name, path, spec.colorspace)
            files = dict(tx.result)
            for name, _p, cpath in made:
                if cpath:
                    files[f"conflict:{name}"] = L.store.put_file(cpath)
            for name, path in lit:  # the image before the light removal, for the review
                files[f"lit:{name}"] = L.store.put_file(path)
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)
        for name in old - set(files):  # tiles that no longer exist
            img = bpy.data.images.get(name)
            if img is not None and img.get("vb_gen"):
                bpy.data.images.remove(img)
        summary = f"{spec.image} {res[0]}x{res[1]}" + (f" x{n} tiles" if n > 1 else "") + \
            (f", {conflicts} px overlap" if conflicts else "")
        rec = {"state": "done", "input_key": self.compose_key(a, m, t, params, maps), "files": files,
               "params": params, "version": self.version, "conflicts": conflicts,
               "summary": summary, "output_digest": facets.combine(*sorted(files.values()))}
        if fitted:  # the tile with the most texels in the fit speaks for the image
            best = max(fitted, key=lambda f: f["n"])
            rec["delight"] = {"k": best["k"], "r": best["r"], "applied": max(f["applied"] for f in fitted)}
        L.set_step(a.uid, ck, rec)
        L.save()
        return conflicts

    @staticmethod
    def _ao_tile(L, a, us, t, k, res):
        """(ao, mask) of the AO units of texture set t on tile k, composited as the bufs loop does."""
        bufs = []
        for u in us:
            r = L.step(a.uid, u.key) if u.map == "ao" and u.texset == t else None
            if r and f"t{k}.img" in r.get("files", {}):
                bufs.append((raster.load(L.store.path(r["files"][f"t{k}.img"]))[..., :1],
                             raster.load(L.store.path(r["files"][f"t{k}.mask"]))[..., 0] > 0.5))
        if not bufs:
            return np.zeros((res[1], res[0]), dtype=np.float32), np.zeros((res[1], res[0]), dtype=bool)
        img, mask, _c = raster.composite(bufs)
        return img[..., 0], mask

    @staticmethod
    def _padded(img, mask, margin, fill, tmpd, name, spec):
        out = raster.dilate(img, mask, margin)
        grown = raster.dilate(mask.astype(np.float32), mask, margin) > 0.5
        out = np.where(grown[..., None], out, fill)
        return raster.save(os.path.join(tmpd, name + ".png"), out, bits=spec.bits, srgb=spec.colorspace == "sRGB")
