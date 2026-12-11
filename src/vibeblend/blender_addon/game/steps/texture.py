"""texture (spec 11, stage 4): the game texture set from material presets and procedural layers.

vb.texture(target, materials={'Wood': 'wood', 'Lid': {'preset': 'steel', 'wear': 0.6}}): keys are slot material
names or part names (a part name wins for all of its slots), values a preset (materials.py) or a dict with 'preset'
and overrides. The background job ('texture') rasterizes the bake meshes per texture set in UV space and evaluates
the layers (texgen) on the baked AO, curvature and normal map; slots without an entry keep the baked base colour,
roughness and metallic (else their material's values, emission included). Writes nothing into the scene: per texture
set BaseColor (sRGB), Normal, Roughness and Metallic go to the store, and merge takes them after authored and before
baked maps; Emissive where a preset ('emission') or a slot material glows, and Height with height=True (the baked
'height' relief plus the presets' detail height); Opacity where the set's presets are see-through or cut out (alpha_mode blend/mask, one mode per
set, else the step stops). Their scales (emission strength, height_m) and the set's alpha [mode, cutoff] are in the
record's data. A preset's 'texture' (Poly Haven) is downloaded once (cache) at the smallest resolution that reaches the texel
density, before the job starts. Without materials the step is done at once ('no materials') and merge uses the bakes
as before."""
import json
import re

import bpy

from .. import bakemaps, facets, ids, ledger, status, step, texgen, worker
from .. import materials as matlib
from .bake import Bake, _bake_objects, _plan, _uv

KEY = "texture"
DEFAULT_BUDGET_S = 25.0
MAX_FAILS = 2  # jobs per input that may fail (one retry for a passing cause such as memory)
JOB_FIELDS = ("job", "job_key", "job_sets", "job_notes", "job_alpha")
INPUTS = ("ao", "curvature", "normal", "basecolor", "roughness", "metallic", "height")
OUTPUTS = ("BaseColor", "Normal", "Roughness", "Metallic")
OPTIONAL = ("Emissive", "Height", "Opacity")
LINE_MAX = 160  # spec 20: a step line <= 40 tokens
TEX_RES = ("1k", "2k", "4k")


def base_textures(presets, density):
    """{preset index: {'id', 'files': {role: path}, 'size': (w, h) m, 'px_per_m'}} for presets with a 'texture'
    ('projected': {'id': 'projected'}, no files): Poly Haven files (cached) at the smallest resolution whose pixels
    per metre reach density (else 4k). Raises ValueError when a texture cannot be found or fetched."""
    from ... import assets
    out = {}
    for i, pr in enumerate(presets):
        q = pr.get("texture")
        if not q:
            continue
        if q == "projected":  # the AI mesh's own back-projected colour: nothing to fetch
            out[i] = {"id": "projected"}
            continue
        try:
            aid = assets._resolve(q, "texture")
            size = assets.tile_size_m(aid) or (1.0, 1.0)
            res = next((r for r in TEX_RES if int(r[:-1]) * 1024 / (size[0] * pr.get("texture_scale", 1.0))
                        >= density), TEX_RES[-1])
            aid, files = assets.texture_files(aid, res, displacement=True)
        except Exception as e:  # offline, unknown id, no diffuse map
            raise ValueError(f"texture {q!r}: {e}") from None
        out[i] = {"id": aid, "files": {r: f for r, f in files.items() if r in ("color", "rough", "metal", "disp")},
                  "size": list(size),
                  "px_per_m": int(res[:-1]) * 1024 / (size[0] * pr.get("texture_scale", 1.0))}
    return out


def _principled(mat):
    """{'color', 'roughness', 'metallic'} of a material's Principled BSDF (its inputs' values, links ignored), and
    'emission' (linear colour times strength) when it glows."""
    out = {"color": [0.8, 0.8, 0.8], "roughness": 0.5, "metallic": 0.0}
    nt = getattr(mat, "node_tree", None) if mat is not None else None
    b = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) if nt is not None else None
    if b is not None:
        out = {"color": [float(c) for c in b.inputs["Base Color"].default_value[:3]],
               "roughness": float(b.inputs["Roughness"].default_value),
               "metallic": float(b.inputs["Metallic"].default_value)}
        ec, es = b.inputs.get("Emission Color"), b.inputs.get("Emission Strength")
        glow = [float(c) * float(es.default_value) for c in ec.default_value[:3]] if ec is not None and es else []
        if glow and max(glow) > 0.0:
            out["emission"] = glow
    elif mat is not None:
        out = {"color": [float(c) for c in mat.diffuse_color[:3]], "roughness": float(mat.roughness),
               "metallic": float(mat.metallic)}
    return {k: ([round(c, 5) for c in v] if isinstance(v, list) else round(v, 5)) for k, v in out.items()}


def _slots(a):
    """[(part uid, bake object, part name, [slot material or None])], by bake object name. The slots are the source
    part's (the bake mesh keeps their material indices)."""
    out = []
    for uid, o in sorted(_bake_objects(a).items(), key=lambda kv: kv[1].name):
        p = ids.find(uid)
        src = p if p is not None and p.type == "MESH" else o
        mats = [s.material for s in src.material_slots] or [None]
        out.append((uid, o, a.part_name(p) if p is not None else o.name[:-len("_bake")], mats))
    return out


def resolve(a, value):
    """materials parameter -> (resolved presets, {bake object name: [preset index or -1 per slot]}, unmapped slot
    names). Raises ValueError for an unknown preset, key or override, with a suggestion."""
    if not value:
        return [], {}, []
    if not isinstance(value, dict):
        raise ValueError("materials must be a dict {material or part name: preset}")
    parts = {a.part_name(p) for p in a.parts}
    names = {s.material.name for p in a.parts for s in p.material_slots if s.material is not None}
    presets, index = [], {}
    for k in sorted(value):
        if k not in parts and k not in names:
            raise ValueError(f"materials: no part or material {k!r}{matlib._suggest(k, parts | names)}")
        try:
            pr = matlib.resolve(value[k])
        except ValueError as e:
            raise ValueError(f"materials[{k!r}]: {e}") from None
        index[k] = len(presets)
        presets.append(pr)
    auto = grip_points(a)
    for pr in presets:
        pts = auto if pr.get("grips") is None else [_point(a, x) for x in pr["grips"]]
        pr["grip_points"] = [list(x) for x in pts] if pr.get("grip", 0.0) > 0.0 else []
    mapping, unmapped = {}, set()
    for _u, o, pn, ms in _slots(a):
        row = []
        for m in ms:
            k = pn if pn in index else m.name if m is not None and m.name in index else None
            row.append(index[k] if k is not None else -1)
            if k is None:
                unmapped.add(m.name if m is not None else f"{pn} (no material)")
        mapping[o.name] = row
    return presets, mapping, sorted(unmapped)


def set_alphas(a, presets, mapping):
    """{texset: [alpha mode, cutoff]} from the presets each texture set's bake objects use. Raises ValueError (the
    fix named) when one set mixes alpha modes."""
    plan = _plan(a)
    used = {}
    for uid, o, _pn, _ms in _slots(a):
        t = plan.get("parts", {}).get(uid, {}).get("texset", "main")
        used.setdefault(t, set()).update(i for i in mapping.get(o.name, []) if i >= 0)
    out = {}
    for t, ix in sorted(used.items()):
        try:
            mode, cut = matlib.alpha_mode([presets[i] for i in sorted(ix)])
        except ValueError as e:
            raise ValueError(f"{e}: give the transparent parts their own export mesh and set "
                             f"(merge=..., texsets={{'<set>': ['<mesh>']}})") from None
        out[t] = [mode, cut]
    return out


GRIP = re.compile(r"handle|grip", re.IGNORECASE)


def grip_points(a):
    """World locations of the empties below the asset's parts named like *Handle* or *Grip* (SOCKET_Handle)."""
    seen, out = set(), []
    for p in a.parts:
        for o in p.children_recursive:
            if o.type == "EMPTY" and GRIP.search(o.name) and o.name not in seen:
                seen.add(o.name)
                out.append(tuple(round(float(c), 4) for c in o.matrix_world.translation))
    return sorted(out)


def _point(a, x):
    if not isinstance(x, str):
        return tuple(round(float(c), 4) for c in x)
    o = bpy.data.objects.get(x)
    if o is None:
        raise ValueError(f"grips: no object {x!r}")
    return tuple(round(float(c), 4) for c in o.matrix_world.translation)


def colour_notes(a, value):
    """Slot materials mapped by a preset alone (no 'color') whose own base colour differs clearly from the preset's:
    the preset's wins, which surprises when the material was coloured on purpose (vb.mat color=...)."""
    out = []
    mats = {s.material.name: s.material for p in a.parts for s in p.material_slots if s.material is not None}
    for k, v in sorted((value or {}).items()):
        if k not in mats or (isinstance(v, dict) and "color" in v):
            continue
        own = _principled(mats[k])["color"]
        pr = matlib.resolve(v)
        if max(abs(c - 0.8) for c in own) < 0.02:  # Blender's default grey: nobody chose it
            continue
        if max(abs(x - y) for x, y in zip(own, pr["color"])) > 0.1:
            out.append(f"{k}: {pr['preset']} colour, own {tuple(round(c, 2) for c in own)} needs 'color'")
    return out


def _composes(a):
    """{texset: {map: compose record}} of the maps bake keeps (done ones only)."""
    L = ledger.current()
    maps = set(Bake()._maps(a))
    out = {}
    for t in bakemaps.texsets(_plan(a)):
        for m in INPUTS:
            rec = L.step(a.uid, bakemaps.compose_key(m, t)) or {}
            if m in maps and rec.get("state") == "done":
                out.setdefault(t, {})[m] = rec
    return out


def _compose_path(a, t, m, rec, tiles=1):
    """Store path of the composed map, or with UDIM tiles the list of its tiles' paths (None when one is missing)."""
    from .. import texset
    from .bake import tile_image
    files, store = rec.get("files", {}), ledger.current().store
    base = texset.image_name(a, t, bakemaps.MAPS[m].image)
    paths = [store.path(files[tile_image(base, k, tiles)]) if files.get(tile_image(base, k, tiles)) else None
             for k in range(tiles)]
    if None in paths:
        return None
    return paths[0] if tiles == 1 else paths


def _rounded(mat):
    return [round(v, 5) + 0.0 for row in mat for v in row]


def scales(a):
    """{texset: {'emission': strength, 'height_m': metres}} of the done texture step (keys where the maps exist)."""
    if not textured(a):
        return {}
    return ((ledger.current().step(a.uid, KEY) or {}).get("data") or {}).get("scales") or {}


def textured(a):
    """{texset: {OUTPUTS or OPTIONAL name: store path, or with UDIM tiles a list of paths}} when the step applies and
    is done, else {} (merge reads it)."""
    st = Texture()
    if not st.applies(a) or status.state(a, KEY) not in step.SATISFIED:
        return {}
    rec = ledger.current().step(a.uid, KEY) or {}
    L = ledger.current()
    path = lambda h: [L.store.path(x) for x in h] if isinstance(h, list) else L.store.path(h)  # noqa: E731
    return {t: {m: path(h) for m, h in files.items()}
            for t, files in ((rec.get("data") or {}).get("sets") or {}).items()}


PBR_CHECKS = ("pbr.albedo", "pbr.metal", "pbr.rough", "tex.normal")


def pbr_line(a):
    """', PBR valid' when the texture step's maps pass the PBR checks qa runs on them (spec step table), else the
    first finding and how many more (vb.qa lists them with their fix)."""
    from .. import checks, texchecks  # noqa: F401 (registers the texture checks)
    ctx = checks.QaCtx(a)
    found = [f for c in PBR_CHECKS for f in checks.REGISTRY[c].fn(ctx)]
    if not found:
        return ", PBR valid"
    f = min(found, key=lambda x: x.severity != "error")
    more = f" (+{len(found) - 1}, vb.qa)" if len(found) > 1 else ""
    return f", PBR {f.severity}: {f.id} {f.text}"[:90] + more


@step.register
class Texture(step.Step):
    name = KEY
    version = 2
    pipeline = True
    order = 77
    after = ("plan", "unwrap", "bake")
    params = {"materials": None, "height": False}

    def applies(self, a):
        return bool(step.resolve_params(self, a)[0].get("materials"))

    def keys(self, a):
        return [KEY]

    def key_for(self, a, params):
        try:
            presets, mapping, _u = resolve(a, params.get("materials"))
        except ValueError as e:
            return facets.combine(self.name, "invalid", str(e))
        if not presets:
            return facets.combine(self.name, "none")
        L = ledger.current()
        comp = [f"{t}/{m}={r.get('output_digest')}" for t, ms in sorted(_composes(a).items())
                for m, r in sorted(ms.items())]
        objs = [json.dumps([o.name, _rounded(o.matrix_world), [_principled(m) for m in ms]])
                for _u, o, _pn, ms in _slots(a)]
        return facets.combine(self.name, str(self.version), str(texgen.VERSION),
                              json.dumps(presets, sort_keys=True), json.dumps(mapping, sort_keys=True),
                              (L.step(a.uid, "unwrap") or {}).get("output_digest", "-"), *comp, *objs,
                              *(["height"] if params.get("height") else []))

    def input_key(self, ctx):
        return self.key_for(ctx.asset, ctx.params)

    def run_all(self, a, force, dry_run, call):
        L = ledger.current()
        rec = dict(L.step(a.uid, KEY) or {})
        jid = rec.get("job")
        active = bool(jid) and worker.status(jid)["state"] in worker.ACTIVE
        params, _ = step.resolve_params(self, a, call)
        try:
            presets, mapping, unmapped = resolve(a, params.get("materials"))
        except ValueError as e:
            return str(e)  # nothing runs, nothing is saved
        for up in self.after:
            s = status.state(a, up)
            if s not in step.SATISFIED:
                if active:
                    worker.cancel(jid)
                    self._clear_job(a, rec)
                return f"needs {up} ({s})"
        try:
            alphas = set_alphas(a, presets, mapping)
        except ValueError as e:
            return str(e)  # nothing runs, nothing is saved
        uv = {t: _uv(a, t) for t in bakemaps.texsets(_plan(a))}
        step._persist_call_params(a, self, call)
        ikey = self.key_for(a, params)
        if rec.get("state") == "done" and rec.get("input_key") == ikey and not force and not active:
            return "unchanged"
        if dry_run:
            return "would texture" if presets else "no materials"
        if not presets:
            if active:
                worker.cancel(jid)
            L.set_step(a.uid, KEY, {"state": "done", "input_key": ikey, "params": params, "version": self.version,
                                    "summary": "no materials", "files": {}, "data": {"sets": {}},
                                    "output_digest": facets.combine("none")})
            L.save()
            return "no materials"
        if active and rec.get("job_key") != ikey:
            worker.cancel(jid)
            active = False
        if (not active and not force and rec.get("state") == "failed" and rec.get("failed_key") == ikey
                and rec.get("fails", 0) >= MAX_FAILS):  # the same input failed twice: no new job until it changes
            return f"failed: {rec.get('error')}"
        if not active:
            try:
                bases = base_textures(presets, max(float(r.get("density") or 1024.0) for r in uv.values()))
            except ValueError as e:
                return str(e)  # nothing runs, nothing is saved
            payload, objs, notes = self._payload(a, presets, mapping, unmapped, uv, bool(params.get("height")), alphas)
            if any(t["id"] == "projected" for t in bases.values()):
                comp = _composes(a)
                lacking = [t for t in bakemaps.texsets(_plan(a)) if "basecolor" not in comp.get(t, {})]
                if lacking:  # the colour would be a flat grey: refuse rather than write it
                    names = [k for k, v in sorted((params.get("materials") or {}).items())
                             if isinstance(v, dict) and v.get("texture") == "projected"]
                    return (f"{', '.join(repr(n) for n in names) or 'projected'}: 'projected' needs a baked "
                            f"colour - bake maps incl. 'basecolor'")
                from .. import intake  # late: intake imports the steps package
                got = (intake.record(a) or {}).get("textured") or []  # presets fill the maps the import lacked
                for t in bases.values():
                    if t["id"] == "projected":
                        t.update(rough="roughness" in got and all("roughness" in comp[s] for s in comp),
                                 metal="metallic" in got and all("metallic" in comp[s] for s in comp))
            payload["textures"] = bases
            notes += colour_notes(a, params.get("materials"))
            payload["faults"] = list((call or {}).get("faults") or [])  # tests: uv_noise (patterns in UV space)
            jid = worker.submit("texture", payload, objs, a.uid, ikey, "read")
            rec.update(job=jid, job_key=ikey, job_sets=[s["texset"] for s in payload["sets"]], job_notes=notes,
                       job_alpha=alphas)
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

    def _payload(self, a, presets, mapping, unmapped, uv, height=False, alphas=None):
        plan = _plan(a)
        comp = _composes(a)
        consts, const_ix = [], {}
        by_set = {}
        for uid, o, _pn, ms in _slots(a):
            t = plan.get("parts", {}).get(uid, {}).get("texset", "main")
            fall = []
            for m in ms:
                c = json.dumps(_principled(m), sort_keys=True)
                if c not in const_ix:
                    const_ix[c] = len(consts)
                    consts.append(_principled(m))
                fall.append(const_ix[c])
            by_set.setdefault(t, []).append({"name": o.name, "slots": mapping[o.name], "fallback": fall})
        sets, objs, missing = [], set(), set()
        for t, items in sorted(by_set.items()):
            r = uv.get(t) or {}
            tiles = int(r.get("tiles") or 1)
            maps = {m: _compose_path(a, t, m, rc, tiles) for m, rc in comp.get(t, {}).items()}
            missing |= {m for m in ("ao", "curvature") if not maps.get(m)}  # the layers' inputs (wear, dirt)
            highlow = any(plan.get("parts", {}).get(i_uid, {}).get("workflow") == "highlow"
                          for i_uid, o, _pn, _ms in _slots(a) if o.name in {i["name"] for i in items})
            if height and highlow and not maps.get("height"):
                missing.add("height")  # the relief of the highs
            sets.append({"texset": t, "res": list(r.get("res") or (1024, 1024)), "margin": int(r.get("margin") or 4),
                         "tiles": tiles,
                         "density": float(r.get("density") or 1024.0), "objects": items,
                         "alpha_mode": (alphas or {}).get(t, ["opaque", 0.5])[0],
                         "maps": {m: p for m, p in maps.items() if p}})
            objs |= {o for o in _bake_objects(a).values() if o.name in {i["name"] for i in items}}
        notes = []
        if missing:
            notes.append(f"missing bakes: {', '.join(sorted(missing))}")
        if unmapped:
            notes.append(f"unmapped: {', '.join(unmapped)} (own values kept)")
        return ({"sets": sets, "presets": presets, "constants": consts, "height": height,
                 "height_span": bakemaps.HEIGHT_SPAN_M}, objs, notes)

    def _fail(self, a, rec, jid, err):
        key = rec.get("job_key")
        fails = rec.get("fails", 0) + 1 if rec.get("failed_key") == key else 1
        self._clear_job(a, rec, state="failed", error=err, failed_key=key, failed_job=jid, fails=fails)

    def _clear_job(self, a, rec, **extra):
        for k in JOB_FIELDS:
            rec.pop(k, None)
        rec.update(extra)
        L = ledger.current()
        L.set_step(a.uid, KEY, rec)
        L.save()

    def _release(self, a, jid, s, ikey, params, rec):
        L = ledger.current()
        from .bake import tile_image
        sets, files = {}, {}
        info = s.get("info") or {}
        tiles = info.get("tiles") or {}
        for t in rec.get("job_sets") or []:
            n = int(tiles.get(t) or 1)
            for m in OUTPUTS + OPTIONAL:
                names = [tile_image(f"{t}.{m}", k, n) for k in range(n)]
                if m in OPTIONAL and names[0] not in s["outputs"]:
                    continue
                lost = next((x for x in names if x not in s["outputs"]), None)
                if lost is not None:
                    worker.mark(jid, "failed", f"{lost} missing")
                    self._fail(a, rec, jid, f"job {jid}: {lost} missing")
                    return f"failed: job {jid}: {lost} missing"
                hs = []
                for x in names:
                    hs.append(L.store.put_file(worker.output_path(s, x)))
                    files[x] = hs[-1]
                sets.setdefault(t, {})[m] = hs[0] if n == 1 else hs
        scl = info.get("scales") or {}
        notes = rec.get("job_notes") or []
        n = len(sets)
        res = info.get("res")
        glow = [t for t in sets if "Emissive" in sets[t]]
        alpha = rec.get("job_alpha") or {}
        see = [t for t in sets if "Opacity" in sets[t]]
        hm = [v["height_m"] for t, v in scl.items() if "Height" in sets.get(t, {}) and "height_m" in v]
        nt = max([int(v) for v in tiles.values()] or [1])
        head = (f"{n} set{'s' if n != 1 else ''}" + (f" at {res[0]}x{res[1]}" if res else "")
                + (f" x{nt} UDIM tiles" if nt > 1 else "")
                + f", {len(params.get('materials') or {})} materials"
                + (", emissive" if glow else "")
                + (f", alpha {alpha[see[0]][0]}" if see and see[0] in alpha else "") + (f", height +-{1000 * max(hm):.3g} mm" if hm else "")
                + (f", {info['seconds']}s" if "seconds" in info else ""))

        def full(pbr):
            t = head + pbr + "".join(f"; {x}" for x in notes)
            return t if len(t) <= LINE_MAX else t[:LINE_MAX - 1] + "…"
        # mode and cutoff change no pixels, but merge builds the material from them: they belong in the digest
        # (only for see-through sets, so opaque assets keep their digest)
        see_alpha = ([json.dumps({t: alpha[t] for t in sorted(sets) if alpha.get(t, ["opaque"])[0] != "opaque"},
                                 sort_keys=True)]
                     if any(alpha.get(t, ["opaque"])[0] != "opaque" for t in sets) else [])
        line = full("")
        new = {"state": "done", "input_key": ikey, "params": params, "version": self.version, "summary": line,
               "files": files, "job_done": jid,
               "data": {"sets": sets, "notes": notes, "missing": info.get("missing", []), "job": jid,
                        "scales": {t: {**scl.get(t, {}), "alpha": list(alpha.get(t, ["opaque", 0.5]))} for t in sets}},
               "output_digest": facets.combine(*[files[k] for k in sorted(files)], *see_alpha)}
        worker.mark(jid, "done")
        L.set_step(a.uid, KEY, new)
        new["summary"] = line = full(pbr_line(a))  # verify: the released maps against the PBR rules
        L.set_step(a.uid, KEY, new)
        L.save()
        return line
