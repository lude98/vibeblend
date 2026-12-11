# VibeBlend benchmark (game section)

`VibeBlend 2.0.0 | Blender 5.2.2 LTS | background | file: (unsaved) | python 3.13.13`

## Game-asset pipeline (test crate, 512x512 texture set)

Fixture -> plan, pivot, hardsurface, freeze, unwrap (layout A), AO bake (bake worker), merge, export Unreal + Godot with reimport check. Tokens = what the AI reads back.

| Step | s | Tokens | Output |
|---|---:|---:|---|
| plan | 0.00 | 23 | `plan Crate: 3 parts (3 midpoly), 2 groups, 2 meshes, 1 texset, target 1024 px/m, res 512x512` |
| pivot | 0.00 | 13 | `pivot Crate: SM_Crate_Body origin, SM_Crate_Lid Hinge` |
| hardsurface | 0.01 | 14 | `hardsurface Crate: 3 parts, bevel 3.91-9mm x2-3, +448 tris` |
| freeze | 0.01 | 9 | `freeze Crate: 3 bake meshes, 484 tris` |
| unwrap | 0.02 | 20 | `unwrap Crate: 18 islands, 187 px/m (target 1024), UV use 58%, 512x512, margin 4px` |
| bake | 6.36 | 14 | `bake Crate: 5 maps, 2 AO groups, 512x512 (ss 2), GPU, 4.8s` |
| merge | 0.16 | 14 | `merge Crate: SM_Crate_Body + SM_Crate_Lid, 484 tris, 1 mat` |
| export unreal | 0.33 | 16 | `export Crate: unreal 2 base FBX, 2 UCX, 2 sockets, reimport pass` |
| export godot | 0.36 | 18 | `export Crate: godot 1 GLB, 2 meshes, 2 collision, 2 sockets, reimport pass` |
| status (`inspect pipeline:Crate`) | | 108 | 9 lines |
| **total** | **7.26** | **249** | |

| Incremental run | s | Steps that ran |
|---|---:|---|
| nothing changed | 0.44 | – |
| Bracket moved 1 cm | 2.03 | pivot, freeze, bake, merge, export unreal, export godot |

| `vb.finalize` (all steps in one call, unreal export) | s | Tokens | Lines | First line |
|---|---:|---:|---:|---|
| nothing changed | 0.90 | 15 | 1 | `finalize Crate: unchanged (8 steps); qa 2 findings (2 warn)` |
| Bracket moved back 1 cm | 2.33 | 91 | 7 | `finalize Crate: done in 1.7s (5 ran, 3 unchanged)` |

| Spec 20 budget | Measured | Target | |
|---|---:|---:|---|
| step line | max 23 tokens | <= 40 tokens | ok |
| `inspect pipeline` | 108 tokens, 9 lines | <= 250 tokens | ok |
| `vb.finalize` unchanged | 1 line | 1 line | ok |
| `vb.finalize` after a change | 91 tokens, 7 lines | <= 300 tokens, <= 15 lines | ok |
| rough shape to checked export | 249 tokens | <= 3000 tokens | ok |

tests/test_game_budgets.py checks the same budgets (plus texture, collision, lod, qa) in the suite.

| Measurement | Value |
|---|---:|
| transaction overhead, crate scene | 0.11 ms |
| transaction overhead, + 1M-quad mesh and 4K image | 0.22 ms |
| AO bake step, 512², GPU (`5 maps, 2 AO groups, 512x512 (ss 2), GPU, 4.8s`) | 5.67 s |
| AO bake step, 512², CPU (`5 maps, 2 AO groups, 512x512 (ss 2), CPU, 6.7s`) | 7.99 s |
| AO bake step, 2048², GPU (`5 maps, 2 AO groups, 2048x2048 (ss 2), GPU, 58.2s`) | 65.27 s |
| AO bake step, 2048², CPU (`5 maps, 2 AO groups, 2048x2048 (ss 2), CPU, 113.8s`) | 119.63 s |

Bake step time includes the job hand-over (input file, worker start, compose); the time in the line is the bake itself. At 512² setup dominates, so GPU and CPU are close.
