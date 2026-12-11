# Roadmap

State: December 2026. VibeBlend 2.0.0 is feature-complete for hard-surface props but **not released yet**. The release waits for the verification runs below.

## Done (2.0 scope)

- **Blender bridge:** MCP server (6 tools, resources), CLI, add-on, headless start, crash and hang recovery, undo and checkpoints, scene doctor, node DSL, version autofix, small views, review sheet, photo comparison, Poly Haven.
- **Game-asset pipeline for props:** profiles and budgets, midpoly, bevel-bake and high/low paths, UVs with texel density, bakes, procedural PBR presets with wear, paint layers, LODs, collision, lightmaps, transparency, mesh optimisation, texture compression, presets and patterns, multi-asset runs (`finalize_all`) with set checks.
- **QA:** geometry, UV, bake, texture, realism and asset-lint checks, calibrated on a CC0 corpus, with automatic fixes.
- **Engines:** export to Unreal (FBX) and Godot (GLB) with re-import checks, and `vb.engine_verify` inside the engines on a hidden desktop.
- **Jointed props:** rig, skinning, named clips, SK_/AS_ export.
- **AI mesh intake:** import, normalisation, cleaning, de-lit colour bake, provenance in the manifest.
- **Safety:** permission tiers, allowed folders, execution log.

## Next: verification on real hardware

These runs need a desktop with a GPU, Unreal 5.9 or Godot 4.7, or a person at the Blender window. Commands, expected results and the results so far are in [docs/auf-dem-pc.md](docs/auf-dem-pc.md).

**Done on Windows (December 2026):** the engine live tests for Godot 4.7.2 and Unreal 5.9 (static props, LODs, jointed props), undo per step and permission tiers in the Blender window (runs 6, 8, 17), the GPU views (run 7), the game-asset benchmarks with GPU and CPU bake (run 5, [docs/benchmark-game.md](docs/benchmark-game.md)), lightmaps, transparency, ACMR and texture compression inside both engines (runs 9–13), the look of an AI asset (run 20) and AI assets through both engines (run 21). Large AI imports (run 19) no longer hang in unwrap: a 400k-triangle low unwraps in 75 s instead of over an hour, but its layout does not fit the tile yet (see below). The first real engine runs found and fixed thirteen bugs; Unreal 5.9 no longer lets Python set LOD screen sizes or skeletal-mesh socket names, so VibeBlend reports both as a warning with instructions.

| Area | What is open |
|---|---|
| Engines | Nanite in a real Unreal import: UE 5.9 builds the reduced fallback of an explicit-tangent mesh without tangents, so platforms without Nanite show no normal map; the verify project renders at shader model 5 and never draws Nanite itself |
| Jointed props | UE 5.9 lets Python neither count skeletal-mesh triangles nor name sockets, so both stay unchecked there (poses, clips and the root scale are checked) |
| AI intake | Calibration on real generator output (run 18) |
| AI intake, large meshes | Above 400k triangles the reduced low stays at 400k: the error that ends the halving is the maximum over all sample points, and on the capped high 6 of 337k points lie over 0.5 px (the 99.9th percentile is 0.41 px). A quantile or the mesh's own noise level as the floor would let it reduce; with over 400 islands Blender's packer leaves UVs outside the 0–1 tile on that low (107 % UV use), so a 1M-triangle import now stops at unwrap after 156 s with that message instead of hanging; then measure the bake at 2048 and 4096 px (run 19) |
| macOS | First run on a real Mac |

## Planned features

In rough order:

1. **Authored rigs and skinning** for characters and animals from existing rigs (no auto-rigging).
2. **Equipment on a foreign skeleton** (skin transfer, pose checks), then animation QA and retargeting.
3. **Retopology improvements** for AI meshes, once real generator output is available.
4. **Shared materials**, then trim sheets and modular kits (1 m grid by default).
5. **Vegetation:** leaf cards, foliage material, trees and bushes with wind and LODs, billboard impostors (Godot on Android first).
6. **USD export** (Blender writes it, `pxr` checks it, Unreal reads it).
7. **Atlases** and octahedral impostors, when mobile measurements call for them.

## Not planned for now

- **Unity:** it would need an engine install to test against; an untested adapter would not meet the project's bar.
- **Auto-rigging:** VibeBlend checks and exports authored rigs instead.
- **Starting 3D generators:** `vb.intake` reads files from any generator but does not run one.

Ideas and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).
