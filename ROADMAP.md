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

**Done on Windows (December 2026):** the engine live tests for Godot 4.7.2 and Unreal 5.9 (static props, LODs, jointed props), undo per step and permission tiers in the Blender window (runs 6, 8, 17), and the GPU views (run 7). The first real engine runs found and fixed seven bugs; Unreal 5.9 no longer lets Python set LOD screen sizes or skeletal-mesh socket names, so VibeBlend reports both as a warning with instructions.

| Area | What is open |
|---|---|
| Engines | Highlight (gloss) check and Nanite in Unreal; lightmaps, transparency, ACMR and texture compression inside Unreal and Godot (runs 9–13) |
| Jointed props | Skeleton, clips, sockets and poses in Unreal and Godot, and a clip that does not start at the rest pose (runs 14–16) |
| AI intake | Calibration on real generator output, and timings of 2048/4096 px bakes on the GPU with up to 1M triangles (runs 18–21) |
| GPU | Game-asset benchmarks (run 5) |
| Window | One Ctrl+Z per bridge call before the steps (the "VibeBlend exec" undo point); worth folding into the last step |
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
