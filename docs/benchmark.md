# VibeBlend benchmark

`VibeBlend 1.2.0 | Blender 5.2.2 LTS | background | file: (unsaved) | python 3.13.13`

Token estimates: text ≈ chars/4, images ≈ w·h/750. Lower is better.

| Task | VibeBlend | Naive | Saving | How measured |
|---|---:|---:|---:|---|
| MCP tool schemas (6 tools) | 665 | – |  | loaded lazily by Claude Code's tool search |
| MCP server instructions | 478 | – |  | loaded at session start |
| Scene overview, 45 objects | 742 | 6523 | 89% | naive = JSON dump of the same fields (indent=2) |
| Verify one edit | 29 | 764 | 96% | diff in the result vs. re-reading the (already compact) scene |
| Write shader graph (noise→ramp→BSDF) | 42 | 191 | 78% | node DSL vs. equivalent bpy code |
| Read shader graph | 90 | – |  | DSL dump, round-trippable |
| Error feedback (typo) | 40 | 49 | 18% | naive traceback has no fix hint: usually costs an extra dir()/docs round trip |
| Visual check (512x288 JPEG) | 197 | 1533 | 87% | naive = full-HD screenshot (after API downscaling) |
| 4 views in one image (quad) | 262 | 6132 | 96% | naive = 4 separate full-HD screenshots |
| Check framing (text report vs camera image) | 122 | 197 | 38% | report: in/cut/outside per object, fill %, margins, fixes; image needs visual estimation |

| Latency (median) | ms |
|---|---:|
| exec round trip (`1+1`) | 1.8 |
| exec incl. headless undo snapshot (45 objects) | 8.7 |
| exec + scene diff (45 objects) | 8.2 |
| exec moving an object: diff + automatic check (45 objects) | 8.4 |
| scene overview | 0.8 |
| api lookup (node sockets) | 0.1 |
| view 512 px | 127 |

## Game-asset pipeline (test crate, 512x512 texture set)

Fixture -> plan, hardsurface, freeze, unwrap (layout A), AO bake (bake worker), merge, export Unreal + Godot with reimport check. Tokens = what the AI reads back.

| Step | s | Tokens | Output |
|---|---:|---:|---|
| plan | 0.01 | 15 | `plan Crate: 3 parts (3 midpoly), 2 groups, 2 meshes, 1 texset` |
| hardsurface | 0.01 | 13 | `hardsurface Crate: 3 parts, bevel 2-6mm x2, +288 tris` |
| freeze | 0.01 | 9 | `freeze Crate: 3 bake meshes, 324 tris` |
| unwrap | 0.02 | 20 | `unwrap Crate: 18 islands, 188 px/m (target 1024), UV use 59%, 512x512, margin 4px` |
| bake | 2.02 | 10 | `bake Crate: ao 512x512, 2 groups, 1.1s HIP` |
| merge | 0.08 | 14 | `merge Crate: SM_Crate_Body + SM_Crate_Lid, 324 tris, 1 mat` |
| export unreal | 0.25 | 16 | `export Crate: unreal 2 base FBX, 2 UCX, 2 sockets, reimport pass` |
| export godot | 0.20 | 18 | `export Crate: godot 1 GLB, 2 meshes, 2 collision, 2 sockets, reimport pass` |
| status (`inspect pipeline:Crate`) | | 85 | 8 lines |
| **total** | **2.60** | **200** | |

| Incremental run | s | Steps that ran |
|---|---:|---|
| nothing changed | 0.16 | – |
| Bracket moved 1 cm | 1.02 | freeze, bake, merge, export unreal, export godot |

| Measurement | Value |
|---|---:|
| transaction overhead, crate scene | 0.14 ms |
| transaction overhead, + 1M-quad mesh and 4K image | 0.19 ms |
| AO bake step, 512², GPU (`ao 512x512, 2 groups, 1.1s HIP`) | 1.85 s |
| AO bake step, 512², CPU (`ao 512x512, 2 groups, 1.0s CPU`) | 1.80 s |
| AO bake step, 2048², GPU (`ao 2048x2048, 2 groups, 5.6s HIP`) | 7.69 s |
| AO bake step, 2048², CPU (`ao 2048x2048, 2 groups, 14.6s CPU`) | 16.87 s |

Bake step time includes the job hand-over (input file, worker start, compose); the time in the line is the bake itself. At 512² setup dominates, so GPU and CPU are close.
