"""Generate skill reference docs from the live code (run with a Python that has `bpy`).

    python tools/gen_docs.py            # writes skills/blender/reference/{vb-helpers,node-dsl,game-assets}.md
"""
import inspect
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
OUT = os.path.join(ROOT, "skills", "blender", "reference")

import bpy  # noqa: E402,F401
from vibeblend.blender_addon import nodedsl, vb  # noqa: E402

SECTIONS = [
    ("Lookup & organisation", ["obj", "ls", "color", "collection", "move", "info"]),
    ("Create", ["mesh", "add", "text", "curve", "light", "camera", "look_at", "studio", "frame_camera"]),
    ("Hard-surface forms (real edges, swept and pressed detail, mostly for <Part>_high)",
     ["tube", "loft", "stamp", "knurl", "rivets"]),
    ("Materials & node trees", ["mat", "assign", "shader", "nodes", "dump", "world"]),
    ("Geometry Nodes", ["gn", "gn_set"]),
    ("Modifiers & shading", ["mod", "shade", "smooth", "uv", "fix_normals", "apply"]),
    ("Transform & layout", ["bbox", "ground", "set_dims", "place_on", "parent", "dup", "grid_layout", "scatter"]),
    ("Measuring and intent", ["measure", "intend"]),
    ("Delete / select / join", ["delete", "clear", "purge", "select", "join"]),
    ("Edit-level access", ["bm", "edit", "ctx"]),
    ("Animation", ["animate", "fcurves", "channelbag", "frames"]),
    ("Render & IO", ["engine", "render", "import_file", "export", "save"]),
    ("Composition and scene checks", ["frame", "check", "pick", "photo_compare"]),
    ("Free CC0 assets (Poly Haven)", ["ph_search", "ph_texture", "ph_hdri", "ph_model"]),
    ("Add-on development", ["reload_addon"]),
    ("Game assets (flow, stops, conventions: game-assets.md; jointed props: rigs.md)",
     ["asset", "game_profile", "finalize", "finalize_all", "status", "plan", "pivot", "rig", "skin", "animation", "hardsurface", "highpoly", "lowpoly", "freeze",
      "unwrap", "bake", "texture", "paint", "merge", "lod", "collision", "export_game", "engine_verify", "qa",
      "qa_waive", "qa_view", "ref_compare", "adopt", "rollback", "cancel"]),
    ("AI meshes (game/intake)", ["intake", "clean"]),
]


def sig(fn):
    try:
        return str(inspect.signature(fn))
    except (TypeError, ValueError):
        return "(...)"


def main():
    os.makedirs(OUT, exist_ok=True)
    done = set()
    lines = ["# vb helper reference", "",
             f"Generated from the code by tools/gen_docs.py (Blender {bpy.app.version_string}). "
             "Angles are degrees, colors '#hex' (sRGB) or linear tuples; everything uses the data API "
             "(no bpy.ops context problems, works headless). `vb.help('name')` shows the same text live.", ""]
    for title, names in SECTIONS:
        lines += [f"## {title}", ""]
        for n in names:
            fn = getattr(vb, n, None)
            if fn is None or n not in vb.__all__:
                continue
            done.add(n)
            doc = inspect.getdoc(fn) or ""
            lines += [f"### `vb.{n}{sig(fn)}`", "", doc, ""]
    rest = [n for n in vb.__all__ if n not in done and n != "help"]
    if rest:
        lines += ["## Other", ""]
        for n in rest:
            fn = getattr(vb, n)
            lines += [f"### `vb.{n}{sig(fn)}`", "", inspect.getdoc(fn) or "", ""]
    with open(os.path.join(OUT, "vb-helpers.md"), "w", encoding="utf-8", newline="\n") as f:  # LF on Windows too
        f.write("\n".join(lines).rstrip() + "\n")

    with open(os.path.join(OUT, "node-dsl.md"), "w", encoding="utf-8", newline="\n") as f:  # LF on Windows too
        f.write("# Node DSL\n\nUsed by `vb.shader`, `vb.nodes`, `vb.gn`, and returned by `inspect mat:Name` / "
                "`vb.dump`. Round-trippable: dump -> edit text -> apply. Applying is idempotent.\n\n```\n")
        f.write((nodedsl.__doc__ or "").strip() + "\n```\n")
    with open(os.path.join(OUT, "game-assets.md"), "w", encoding="utf-8", newline="\n") as f:  # LF on Windows too
        f.write(game_assets())
    with open(os.path.join(OUT, "intake.md"), "w", encoding="utf-8", newline="\n") as f:  # LF on Windows too
        f.write(intake_reference())
    print("wrote", OUT, "missing sections for:", rest)


GAME_HEAD = """# Game assets (props for Unreal 5.9 and Godot 4.7)

`vb.help('finalize')` etc. show the live text; details in docs/*.md (bake, texturierung, lod-kollision, qa, engines).

## Flow

1. Block out the prop as parts in a collection (or a root object with children): one object per rigid piece, real
   size in metres, Z up, front -Y. Name materials by role (Wood, Steel): slot names choose texture presets.
2. `vb.asset('#Crate', ...)` once: `rigid_groups={'lid': ['Lid', 'Handle']}` for parts that move,
   `merge={'SM_Crate_Lid': [...]}` (default 'all': one mesh, so name one mesh per rigid group when there are
   several; 'none' one per part, 'material' / 'collection' one per slot material / sub-collection, split by rigid
   group; vb.asset prints the names), `pivots={'SM_Crate_Lid': 'Hinge'}`, profile keys (camera, platform, importance),
   `workflow` / `part_workflows`, `materials`, `lods`, `collision`. Only given keys become explicit; the rest
   follows the profile (`vb.game_profile()`).
3. `vb.finalize('#Crate')`: plan .. export, only what changed (1 line if unchanged). A bake or texture job past
   `budget_s` returns its job line: call the same again to resume (`vb.cancel(job)` stops it). Repeat after
   changes. `atomic=True`: all or nothing. `vb.finalize_all()`: every asset of the scene, one shared budget, then
   set checks (texel, units, pivots, names).
4. The qa line: `vb.qa('#Crate', fix='safe')` tunes parameters until clean, `vb.qa_view(id)` shows a
   crop, `vb.qa_waive(id, why)` accepts a finding. Fix lines give their cost (`redoes ...: ~40 min`): ask first.
5. Look at milestones only: view `mode='qa'`, `target='#Crate'` (<= 2 per asset).
6. In the engine (if installed): `vb.engine_verify('#Crate')`, call again to collect.

Single steps (`vb.plan`, `vb.unwrap`, `vb.bake`, ...) are for targeted changes: each is transactional (verified or
rolled back), skips unchanged work and never overwrites hand edits. `vb.status('#Crate')`: one line
per step plus reason if not done. `inspect pipeline:Crate/bake`: per key params, time,
outputs. `inspect qa:Crate`: open findings with fixes. `vb.rollback('#Crate', to='unwrap')` undoes this
asset's later runs. Unknown params are refused with a hint; `vb.help('unwrap')` lists them.

## Three bake ways

| way | use when | low poly | bake |
|---|---|---|---|
| `midpoly` (default) | bevels the budget can carry | bevel + weighted normals (face strength) | AO and material masks |
| `bevelbake` | many small hard edges | stays sharp | bevel shader rounds edges in the normal map |
| `highlow` | detail beyond the triangle budget | source, authored `<Part>_low`, or reduced from the high (`vb.lowpoly(reduce=True)`) | normals projected from `<Part>_high` (authored, floaters `<Part>_high_<x>`, or built: `method='subd'`, `'remesh'`, `'source'` = a sculpt or scan), cage per part |

Per part: `part_workflows={'Bracket': 'highlow'}`. A sculpt or scan: `vb.highpoly('#Rock', method='source')`, then
`vb.lowpoly` decimates it to `<Part>_reduced`, the coarsest mesh within `max_px` (`reduce={'Rock': 2000}`: triangles); freeze bakes onto it.
Instances (geometry nodes, collection empties) below a part are baked and exported with it.
"""

GAME_TAIL = """
## States and protection

Steps: `done`, `stale` (the line says why: `params changed: res`, `defaults changed: margin_px`,
`freeze changed`, `inputs changed`), `edited` (an output changed outside the step, protected: `Body_bake by hand`
or `by AI code`), `conflict`,
`missing`, `failed`, `todo`; adopted outputs `locked` (inputs as at adoption) or `frozen` (inputs changed since).
Jobs: `queued`, `running`, `ready`, `done`, `cancelled`, `failed`.
- Hand edits stay: `vb.adopt('Body_bake')` keeps an edited output, `force=['Body_bake']` on the step replaces it.
  Raw-bpy edits by the AI count as AI edits: `force=True` replaces them.
- `vb.freeze('#Crate', uv='transfer')` carries hand-moved UV islands onto new bake meshes.

## Planned stops (not errors)

- `edited by hand: X (protected)`: adopt it or force it, never delete and rebuild. Painted merged maps:
  `vb.paint('#Crate', adopt=True)` makes the painting a layer.
- After `vb.paint(...)`: a new UV layout stops with `conflict` until `vb.unwrap('#Crate', paint='transfer')`.
- `conflict: shared with another asset`: an object belongs to two assets.
- `finalize atomic run open` (vb.status): `vb.finalize(..., atomic=True)` resumes, `vb.rollback` discards.
- `made with Blender 5.2.2, now 5.2.5: patch change, results kept` (vb.status): a note; a new minor version makes steps `stale`.
- export `... belong to another export in that folder`: give `vb.export_game('#Crate', out=dir)` once (kept).

## Engine conventions

- Unreal: `SM_<Asset>_<Mesh>.fbx` per export mesh with `UCX_<mesh>_NN` collision and `SOCKET_<name>`, LODs as
  `SM_<..>_LOD1.fbx`; textures `T_<Asset>[_<set>]_BaseColor`, `_Normal` (OpenGL) + `_Normal_DX`, `_ORM` (R AO,
  G roughness, B metallic), optional `_Emissive` (sRGB, times the strength in `manifest.json` `texture_scales`) and
  `_Height` (0.5 = the low's surface, 0/1 = -/+ `height_m`); slot `M_<Asset>_<set>`. Shell: `vibeblend ue-import DIR
  --project P`.
- UDIM (`vb.unwrap(udim=True)`, Unreal only): every step works per tile; merge makes one tiled image per map, the export
  writes `T_<..>_<Map>.1001.png`, `.1002.png`, ... (Unreal virtual textures: enable them in the project).
  `vb.paint(..., tile=1002)` paints one tile; authored maps take one 0-1 tile only.
- Godot: one GLB (Y up, embedded textures with emissive strength, `-convcolonly` collision; `_Height` lies next to it:
  glTF has no height map), LOD ranges via `vb_post_import.gd`. Shell: `vibeblend godot-import DIR --project P`.
- Every export is re-imported and checked (dims, tris, slots, UVs, collision, sockets, normals, tangents) before
  anything is published, with `manifest.json`.

## Design checklist

Use the check sheet (`view(mode='qa', target='#Crate')`). Its last line, `design: ...`, gives the
size, the design camera's scale (1 px = N mm), parts far from the median detail (tris/m2) and the share of the form
edges left sharp: hints, not findings. `look: ...` above it: the beauty render's value range (dark, bright or
flat: change value, not only hue).

- Silhouette first: the beauty tile should name the object at thumbnail size. Chamfer the edges a player sees
  (sharp share near 0 % for props); no detail below 1 px at the design camera.
- Proportions from the real thing: compare the `design:` size with reference/real-props.md (measures of props and
  the hand; manufacture -> radii, tool, wear).
- Form language: one family of radii per asset (`vb.mesh(..., bevel=)`); large, medium and small forms (about
  60/30/10 % of the surface): tapering forms (`vb.loft`), pressed panels, beads, knurls on the `<Part>_high`
  (`vb.stamp`, `vb.knurl`), bent rods and welds (`vb.tube(fillet=)`), rivets (`vb.rivets`) as floaters.
- Detail where the eye goes: a part named under `detail tris/m2` is either the focus (lock, hinge, logo) or wastes
  triangles; backs and undersides stay plain.
- Wear logic: wear on exposed edges and corners, dirt in cavities and towards the floor, nothing where neither
  hands nor weather reach (preset `wear`/`dirt`, `vb.paint` layers for story marks).
- Real size, clean transforms; pivots where parts turn (empty), base or centre for floor props.
- Moving parts in their own rigid group (AO is baked per group: a lid does not darken the box below).
- No long ngons on curved surfaces (shading); `qa` names the spot.
- One texel density per asset; logos and text need it (raise `res` or `importance`).
- Collision simple (box or convex per part); LODs for Unreal without Nanite above ~2000 triangles.
  `nanite=True` (profile): the Unreal import builds Nanite with explicit tangents (the file's MikkTSpace).

## Typical findings

- `needs <step> (<state>)`: run that step (finalize does it in order).
- `bake.miss` on highlow: raise the cage (`cage={'Part': 0.01}`) or move the high closer. Misses at the low's hard
  edges are filled already; the rest are holes in the high or a wrong cage. Rays hitting the high's back take the
  low's normal: no action.
- `bake.compare`: parallax of relief the low bridges (over 1 px: deep grooves, rope crossings) is not counted; a
  finding is a map that is off. With the smoothing fix check smoothing and UV stretch. `parallax only` (parts with a
  cage object): fine seen frontally; model the low closer there or waive it.
- `uv.density` low: raise `res` (or 'auto'), fewer parts per texture set, `importance='hero'`.
- `tex.seam`: a texture pattern breaks at a UV seam (patterns are 3D: usually a hand-made image).
- `pbr.colorspace`: run the fix line (data maps Non-Color, colour maps sRGB), then bake again.
- `budget.tris` (recommendation): lower bevel segments, `lods='auto'`, or accept with `vb.qa_waive`.
- `look.*` (toy look: even gloss, flat colour, no wear or dirt, edges under 1 px round): fix the named preset key
  or bevel, or waive by intent.
"""


INTAKE_HEAD = """# AI meshes (GLB / OBJ / FBX from a generator)

`vb.intake(...)` reads a file (never starts a generator); docs/intake.md has the details (German).

## Flow

1. `vb.intake('gen/helmet.glb', dims=(0.24, 0.3, 0.28), tool='trellis2', license='MIT')`: asset `#helmet`, one part at
   real size, up +Z, pivot at the base centre, transforms applied. Size: `height_m=`, `dims=` (a number =
   longest side, or x, y, z after up/front), else the file, else the size table by name. `up=` / `front=` name axes as
   imported; 'auto' keeps +Z and never turns 180 degrees (a lying object stands up; upside down needs `up=`). Front is
   -Y only with `front=`: 'auto' never yaws (a mirror plane gives an `intake.orient` hint).
   `kind='hardsurface'|'organic'` (organic: smooth high). The same file again normalises in place, keeping what the call omits
   (`dims='file'`: file size); another file under the name is refused. glTF without metallic-roughness data is reset to metal 0 / rough 0.5. Vertex colours stay.
2. `vb.finalize('#helmet')`: clean, highpoly (method 'intake' = the cleaned import), lowpoly (reduced from it), freeze,
   unwrap, bake, ... Normal and AO bake from the clean high; colour, roughness, metallic from the untouched import.
   Intake sets workflow highlow, bake maps basecolor roughness metallic normal ao, `delight='auto'`.
   Lowpoly reduces to the coarsest mesh within `max_px` of the high; over budget `low_budget` warns: use
   `vb.lowpoly('#helmet', reduce=<tris>)` or a larger `max_px=`. hardsurface runs too (smooth shading); its edits stale clean..freeze.
3. `texture materials={'Helmet': {'preset': 'plastic', 'texture': 'projected'}}`: the baked colour is the base,
   presets fill only missing maps.
4. `vb.qa('#helmet')` reports the `intake.*` findings below; waive what is intended.

## Clean stages (`vb.clean`, run by finalize)

Weld, loose fragments, cap, holes, hidden faces, normals, manifold count, remesh. The import is never changed.
- `fragments=0.001`: pieces under this share of the area, farther from the rest than 0.2 % of the diagonal, are
  deleted (a washer on a screw stays). 0 keeps all.
- `max_tris=400000`: the working high is decimated above this before the ray stages.
- `holes_mm=None`: fills border loops whose own bbox diagonal is <= 8 % of the object diagonal; a number = that limit
  in mm; 0 = none.
  Open borders left are legal game geometry (`intake.holes` is info).
- `internal=True`: faces no ray from outside reaches are deleted (False keeps and reports them).
- `remesh='auto'`: voxel remesh only if edges with more than 2 faces remain; True forces, False never.

## Light

The colour carries the generator's light: luminance ~ albedo x ao^k. Bake param `delight`: 'auto' removes it only when
the fit shows it (correlation r >= 0.5, slope k >= 0.1), a number 0..1 is the strength (k clipped to 1.5, gain up to 4,
texels with ao < 0.05 stay; a slope k < 0.1 removes nothing, also for a number), None keeps the light and
`intake.light` still warns (waive a deliberate choice with `vb.qa_waive`). The bake record keeps the fit (k, r, applied) and the colour
before removal as `lit:<image>` (only when light was removed).
"""

INTAKE_CHECKS = (  # (id, severity, means, fix): keep in step with game/intakechecks.py
    ("intake.scale", "warn", "size from the file or the table, not confirmed", "intake dims=(x, y, z)"),
    ("intake.orient", "info", "another up or a mirror plane gives a front hint", "intake up= / front="),
    ("intake.source", "info", "tool or licence missing, or a licence note", "intake tool=, license="),
    ("intake.fragments", "warn", "pieces kept, or over 0.5 % of the area removed", "clean fragments="),
    ("intake.internal", "warn", "hidden faces left, or over 40 % removed", "clean internal="),
    ("intake.holes", "info", "open borders left", "clean holes_mm="),
    ("intake.manifold", "error", "non-manifold edges after cleaning", "clean remesh=True"),
    ("intake.light", "info/warn", "light removed / colour still follows AO", "bake delight='auto'"),
    ("intake.texel", "info", "source texture under half the target texel density", "texture materials="),
)


def intake_reference():
    import sys as _s
    G = _s.modules[vb.__name__.rpartition(".")[0] + ".game"]
    step, intake = G.step, G.intake
    lines = [INTAKE_HEAD.rstrip(), "", "## Steps", ""]
    rows = []
    for c in sorted(step.REGISTRY.values(), key=lambda c: (c.order, c.name)):
        if getattr(c, "doc_page", None) != "intake":
            continue
        params = ", ".join(f"{k}={_num(v)}" for k, v in c.params.items())
        rows.append((c.order, f"`{c.name}`", ", ".join(c.after) or "-", params or "-"))
    lines += _table(("order", "step", "after", "defaults"), rows)
    lines += ["", "## Checks", ""]
    lines += _table(("id", "severity", "means", "fix"), [(f"`{i}`", sv, w, f"`{f}`") for i, sv, w, f in INTAKE_CHECKS])
    lines += ["", "## Sources and licences", "",
              "`tool=` is recorded; a note other than plain MIT shows as `intake.source`. No legal advice: check the "
              "terms before shipping.", ""]
    lines += _table(("tool", "note"), [(f"`{k}`", v) for k, v in intake.TOOLS.items()])
    return "\n".join(lines) + "\n"



def _table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    return out + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]


def _num(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


def game_assets():
    import sys as _s
    G = _s.modules[vb.__name__.rpartition(".")[0] + ".game"]
    step, profile, materials = G.step, G.profile, G.materials
    lines = [GAME_HEAD.rstrip(), "", "## Steps (pipeline order)", ""]
    rows, only = [], []
    for c in sorted(step.REGISTRY.values(), key=lambda c: (c.order, c.name)):
        if not c.pipeline or getattr(c, "doc_page", None) == "intake":
            continue
        if c.asset_kinds:
            only.append(f"{c.order} `{c.name}`")
            continue
        params = ", ".join(f"{k}={_num(v)}" for k, v in c.params.items() if not isinstance(v, dict))
        rows.append((c.order, f"`{c.name}`", ", ".join(s for s in c.after if s != "plan") or "-", params or "-"))
    lines += _table(("order", "step", "after (+plan)", "defaults"), rows)
    if only:
        lines += ["", "Jointed only (rigs.md): " + ", ".join(only) + "."]
    lines += ["", "## Budgets (recommendations, never locks)", ""]
    rows = []
    for name, p in profile.PLATFORMS.items():
        t = p["tris"]
        rows.append((f"`{name}`", p["max_res"], p["sil_px"], t["hero"], t["standard"], t["background"]))
    lines += _table(("platform", "max res", "silhouette px", "tris hero", "standard", "background"), rows)
    lines.append("")
    rows = []
    for name, cam in profile.CAMERAS.items():
        rows.append((f"`{name}`", round(profile.px_per_m(cam))))
    lines += _table(("camera", "px/m"), rows)
    imp = ", ".join(f"{k} x{_num(v)}" for k, v in profile.IMPORTANCE.items())
    lines += ["", f"Texel target = camera px/m x importance ({imp}); `res='auto'` picks the smallest power of two.",
              "", "## Material presets (`materials={'Wood': 'wood', 'Lid': {'preset': 'steel', 'wear': .6}}`)",
              ""]
    rows = []
    for name, p in materials.PRESETS.items():
        d = dict(materials.DEFAULT, **p)
        layers = [k for k in ("grain", "rust", "brushed", "piece_var", "edge_dirt", "weave", "pores") if d.get(k)]
        if d.get("alpha_mode") != "opaque":
            layers.append(f"alpha {_num(d['alpha'])}, {d['alpha_mode']}")
        layers = ", ".join(layers) or "-"
        rows.append((f"`{name}`", _num(d["roughness"]), _num(d["metallic"]), layers))
    lines += _table(("preset", "rough", "metal", "extra layers"), rows)
    lines += ["", "All presets: edge wear (`wear`, `wear_width` in m), grime (`dirt`; `dust`, `smudges` its share),",
              "`scratches` (not rope). Any key can be overridden per material or part (docs/texturierung.md).",
              "`'alpha'` (0..1), `'alpha_mode'` (`opaque`, `mask` + `alpha_cutoff`, `blend`): one mode per texture set:",
              "give see-through parts their own set (`texsets=`).",
              "`'emission': (r, g, b)` and `'emission_strength'` make a slot glow (Emissive map);",
              "`vb.texture(..., height=True)` adds a Height map (bake `maps=[..., 'height']` first for the relief",
              "of highlow parts). `'texture': 'wood_planks_dirt'` (a Poly Haven id or search words) replaces the",
              "procedural base layer with that photo, projected over world position at real size (`texture_scale`);",
              "wear, dirt and scratches stay.",
              GAME_TAIL.rstrip()]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
