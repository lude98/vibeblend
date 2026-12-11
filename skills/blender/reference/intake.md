# AI meshes (GLB / OBJ / FBX from a generator)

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

## Steps

| order | step | after | defaults |
|---|---|---|---|
| 25 | `clean` | plan | fragments=0.001, internal=True, holes_mm=None, remesh=auto, max_tris=400000 |

## Checks

| id | severity | means | fix |
|---|---|---|---|
| `intake.scale` | warn | size from the file or the table, not confirmed | `intake dims=(x, y, z)` |
| `intake.orient` | info | another up or a mirror plane gives a front hint | `intake up= / front=` |
| `intake.source` | info | tool or licence missing, or a licence note | `intake tool=, license=` |
| `intake.fragments` | warn | pieces kept, or over 0.5 % of the area removed | `clean fragments=` |
| `intake.internal` | warn | hidden faces left, or over 40 % removed | `clean internal=` |
| `intake.holes` | info | open borders left | `clean holes_mm=` |
| `intake.manifold` | error | non-manifold edges after cleaning | `clean remesh=True` |
| `intake.light` | info/warn | light removed / colour still follows AO | `bake delight='auto'` |
| `intake.texel` | info | source texture under half the target texel density | `texture materials=` |

## Sources and licences

`tool=` is recorded; a note other than plain MIT shows as `intake.source`. No legal advice: check the terms before shipping.

| tool | note |
|---|---|
| `trellis` | MIT |
| `trellis2` | MIT; nvdiffrast parts have their own licence |
| `meshy` | Free plan: CC BY 4.0, credit Meshy; paid plans: yours |
| `tripo` | free-tier terms unclear: check before shipping |
| `rodin` | free-tier terms unclear: check before shipping |
| `hunyuan3d` | licence excludes the EU, UK and South Korea |
| `pixal3d` | terms not checked |
