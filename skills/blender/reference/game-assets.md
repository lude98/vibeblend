# Game assets (props for Unreal 5.9 and Godot 4.7)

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

## Steps (pipeline order)

| order | step | after (+plan) | defaults |
|---|---|---|---|
| 10 | `plan` | - | - |
| 15 | `pivot` | - | - |
| 20 | `hardsurface` | - | segments=None, angle=30, width=None, radius=None |
| 30 | `highpoly` | - | method=subd, level=2, angle=30 |
| 40 | `lowpoly` | hardsurface | reduce=None, max_px=None |
| 50 | `freeze` | hardsurface | - |
| 60 | `unwrap` | freeze | layout=auto, angle=60, margin_px=None, texel=None, res=None, udim=False |
| 70 | `bake` | freeze, unwrap | maps=None, samples=64, margin_px=None, ao_distance=None, supersample=None, thickness_distance=None, curvature_px=2, cage=None, delight=None |
| 77 | `texture` | unwrap, bake | materials=None, height=False |
| 80 | `merge` | pivot, freeze, unwrap, bake | lightmap=False |
| 84 | `lod` | pivot, merge | lods=None, lod_ratio=0.5, lod_min_tris=64 |
| 86 | `collision` | pivot, merge | collision=None, coll_max_verts=32 |
| 90 | `export` | merge | engine=None, out=None, compress=None |

Jointed only (rigs.md): 82 `rig`, 83 `skin`, 88 `animation`.

## Budgets (recommendations, never locks)

| platform | max res | silhouette px | tris hero | standard | background |
|---|---|---|---|---|---|
| `pc_high` | 4096 | 0.5 | 60000 | 20000 | 4000 |
| `console` | 4096 | 0.5 | 40000 | 12000 | 3000 |
| `mobile` | 2048 | 1.0 | 8000 | 3000 | 800 |

| camera | px/m |
|---|---|
| `first_person` | 1024 |
| `third_person` | 512 |
| `topdown` | 217 |
| `ortho_2_5d` | 180 |

Texel target = camera px/m x importance (hero x2, standard x1, background x0.5); `res='auto'` picks the smallest power of two.

## Material presets (`materials={'Wood': 'wood', 'Lid': {'preset': 'steel', 'wear': .6}}`)

| preset | rough | metal | extra layers |
|---|---|---|---|
| `wood` | 0.72 | 0 | grain, piece_var, edge_dirt |
| `painted_metal` | 0.52 | 0 | - |
| `steel` | 0.4 | 1 | brushed |
| `iron` | 0.6 | 0 | rust |
| `rope` | 0.88 | 0 | - |
| `plastic` | 0.5 | 0 | - |
| `rubber` | 0.82 | 0 | - |
| `glass` | 0.05 | 0 | alpha 0.25, blend |
| `stone` | 0.73 | 0 | piece_var |
| `concrete` | 0.85 | 0 | pores |
| `plaster` | 0.85 | 0 | - |
| `fabric` | 0.74 | 0 | weave |
| `leather` | 0.52 | 0 | pores |
| `ceramic` | 0.08 | 0 | - |

All presets: edge wear (`wear`, `wear_width` in m), grime (`dirt`; `dust`, `smudges` its share),
`scratches` (not rope). Any key can be overridden per material or part (docs/texturierung.md).
`'alpha'` (0..1), `'alpha_mode'` (`opaque`, `mask` + `alpha_cutoff`, `blend`): one mode per texture set:
give see-through parts their own set (`texsets=`).
`'emission': (r, g, b)` and `'emission_strength'` make a slot glow (Emissive map);
`vb.texture(..., height=True)` adds a Height map (bake `maps=[..., 'height']` first for the relief
of highlow parts). `'texture': 'wood_planks_dirt'` (a Poly Haven id or search words) replaces the
procedural base layer with that photo, projected over world position at real size (`texture_scale`);
wear, dirt and scratches stay.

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
