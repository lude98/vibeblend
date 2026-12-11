# VibeBlend: Blender 4.2–5.3 for AI vibecoding

**Deutsch:** [README.de.md](README.de.md)

VibeBlend connects Claude Code and other MCP clients, such as Claude Desktop, Cursor, VS Code, Codex CLI and Gemini CLI, to Blender. Blender can run with its window open or headless in the background. VibeBlend is built for short feedback loops and small context use. The model gets compact scene diffs instead of large JSON dumps, node graphs as an editable short language, and small preview images instead of full-HD screenshots.

It has no dependencies beyond the Python standard library and Blender. Version 2.0 adds a **game-asset pipeline**: from a blockout to a checked export for Unreal Engine and Godot, in one call (`vb.finalize`).

```
Claude Code ──(MCP stdio)──► vibeblend mcp ──┐
Claude Code ──(MCP HTTP)─────────────────────┼──► Blender add-on (127.0.0.1:9877)  ← GUI
Shell/agent ──(CLI: vibeblend py …)──────────┘    or headless Blender (:9878), started on demand
```

> **Status:** 2.0.0 is not released yet. `master` is the development state. The Blender side is tested on Blender 4.2–5.3 headless (Linux) and on Windows 11. Some newer engine features have not yet run inside Unreal and Godot. [ROADMAP.md](ROADMAP.md) lists what is open.

## Why

AI models tend to fail at Blender in the same places. This table shows how VibeBlend handles each one:

| Problem | What VibeBlend does |
|---|---|
| Models write Blender 3.x/4.x code that breaks in 5.x | **Version autofix and hints.** Outdated calls are rewritten (`autofix: …`). The `api` tool answers from the running Blender version, and a verified list of API changes from 4.2 to 5.3 ships with the skill. |
| Scene dumps fill the context | **Compact scene overview**, about 89 % smaller than a JSON dump of the same fields. Every change returns a **diff**, so the model never needs to query the scene again. |
| Node setups in bpy are long and error-prone | **Node DSL** for materials, Geometry Nodes, compositor and world. It is short, idempotent text, and you read and write in the same format. |
| Errors without a fix cost extra rounds | **Errors with live hints**: `Object has: location, …`, valid enum values, operator parameters, "did you mean". |
| Screenshots are expensive | **Small views**: 512 px is about 200 tokens, framed exactly on the objects. `quad` shows four views in one image. Without a GPU, views fall back to a clay render. |
| Experiments break the scene | **Undo and redo, even headless**, plus named **checkpoints**. |
| An endless loop or a segfault takes Blender down | **Crash and hang recovery.** The MCP bridge restarts headless Blender, restores the scene from before the failed call and tells the model what happened. |
| Models misjudge space: objects float, sink or intersect | **Scene doctor** (`vb.check()`), run automatically after each call. It reports floating, sunken and intersecting objects, loose parts, z-fighting, wrong scale, missing light or camera, broken materials, flipped normals and bad lighting, each with a fix. |
| Models judge their own renders too kindly | **Reviewer agent** with a fresh context per round. It sees only the brief, the reference and a review sheet (colour and clay), never the code. `vb.photo_compare` does the same check against a photo. |
| Home-made textures look fake | **Poly Haven** (CC0) is built in: PBR textures at real-world scale, HDRIs and models. |

## Measurements

Measured with `tools/benchmark.py` against Blender 5.3, headless. Text tokens are counted as characters / 4. Image tokens are width × height / 750. "Naive" is what a simple exec/JSON bridge returns for the same information. Details are in [docs/benchmark.md](docs/benchmark.md).

| Task | VibeBlend | Naive | Saved |
|---|---:|---:|---:|
| Scene overview, 45 objects | 742 | 6523 | 89 % |
| Verify one change (diff instead of a new query) | 29 | 764 | 96 % |
| Write a shader graph (noise → ramp → BSDF) | 42 | 191 | 78 % |
| Visual check, 512×288 instead of a full-HD screenshot | 197 | 1533 | 87 % |
| Four views in one image instead of four screenshots | 262 | 6132 | 96 % |
| MCP tool schemas (6 tools, loaded on demand) | 665 | | |

The game-asset pipeline takes the test crate from rough shape to a checked Unreal and Godot export in 7 s and 249 tokens. An AO bake at 2048² takes 58 s on a desktop GPU and 114 s on the CPU ([docs/benchmark-game.md](docs/benchmark-game.md)).

## Installation

### 1. Python package (CLI and MCP server)

```bash
pip install git+https://github.com/lude98/vibeblend
```

Or install it isolated with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install git+https://github.com/lude98/vibeblend
```

This installs the commands `vibeblend` and `vibeblend-mcp`. To check the setup, run:

```bash
vibeblend doctor
```

### 2. Blender add-on (for work in the Blender window)

```bash
vibeblend install-addon
```

This works from Blender 4.2 on. To install by hand instead, run `vibeblend addon-zip ~/vibeblend-addon.zip`, then in Blender use *Edit → Preferences → Get Extensions → ⌄ → Install from Disk…*. The server starts on `127.0.0.1:9877`. The **VibeBlend** tab in the 3D view sidebar (N) shows its status.

**Without the Blender window** you install nothing: when no Blender is running, VibeBlend starts a headless Blender on port 9878. It searches in this order:

1. `VIBEBLEND_BLENDER`
2. the standard install paths
3. on Windows only: the `.blend` file association, `Blender*` folders in drive roots and all Steam libraries
4. `PATH`

A Python with the pip package `bpy` also works (`VIBEBLEND_PYTHON`).

### 3. Connect your AI client

**Claude Code plugin (recommended).** The plugin brings the MCP server, a skill with Blender 5.x knowledge, a builder agent and a reviewer agent:

```bash
claude plugin marketplace add lude98/vibeblend
claude plugin install vibeblend@vibeblend
```

**Claude Code by hand.** Over stdio (starts headless Blender on demand):

```bash
claude mcp add --transport stdio blender -- vibeblend-mcp
```

Or over HTTP, straight into the running add-on:

```bash
claude mcp add --transport http blender http://127.0.0.1:9877/mcp
```

**Other clients.** `vibeblend config desktop|cursor|vscode|codex|gemini|opencode|cline` prints the matching configuration.

**Without MCP.** Agents with a shell can use the CLI. This is the leanest option, because no tool schemas are loaded:

```bash
vibeblend py <<'EOF'
vb.mesh('monkey', mat=vb.mat('Gold', '#d4a017', metal=1, rough=.25))
vb.studio()
EOF
vibeblend view -v quad -o view.jpg
```

## The 6 tools

| Tool | Purpose |
|---|---|
| `python` | Runs Python in a persistent namespace (`bpy`, `D`, `C`, `bmesh`, `Vector`, `math`, `vb` …). Returns the output, the value of the last expression and a scene diff. |
| `scene` | Compact overview by collection, with filters and detail level 0–2. |
| `inspect` | Details of an object, material or node group (as DSL), render settings, or any Python expression. `check` runs the scene doctor. |
| `api` | Live API of the running version: properties, operators, node sockets, modifiers, search. |
| `view` | Small JPEG: `auto`, `camera`, `persp`, `front`, `right`, `top`, `quad`, `sheet` (review sheet), `frames` (animation contact sheet). `mode='text'` returns a framing report without an image. |
| `checkpoint` | `save`, `restore`, `list`, `delete`, `undo`, `redo`, with or without the window. |

### Node DSL example

```python
vb.shader('Rust', """
noise = TexNoise; Scale=6; Detail=8
ramp = ValToRGB; ramp=[(0.35,'#3b1d0e'),(0.7,'#b5651d')]
noise.Fac > ramp.Fac
ramp.Color > bsdf.Base Color
noise.Fac > bsdf.Roughness
""")
```

`name = Type; k=v` creates or changes a node, `a.Out > b.In` links two sockets and `-name` deletes a node. Sending the same text again creates no duplicates. `inspect mat:Rust` returns this format.

## Game assets: from model to engine export

Props go through a pipeline of steps. Each step answers in one line, skips unchanged work and protects manual edits. `vb.finalize` runs every step that applies to the asset:

```python
vb.asset('#Crate', camera='first_person', platform='pc_high',
         materials={'Wood': 'wood', 'Iron': 'iron'}, lods='auto', collision='auto')
vb.finalize('#Crate')                        # plan … bake, texture, merge, lod, collision, export
vb.export_game('#Crate', engine='godot')     # second engine
```

What the pipeline covers:

- **Geometry:** blockout to game mesh (midpoly, bevel bake or high/low), UV unwrap with texel-density targets, LODs and collision.
- **Bakes and textures:** baked maps, procedural material presets with edge wear in metres, paint layers, texture compression and lightmap UVs.
- **QA:** checks on geometry, UVs, bakes, textures and realism. The thresholds are calibrated on a CC0 asset corpus. `vb.qa` can fix many findings itself.
- **Export:** FBX for Unreal and GLB for Godot, with a re-import check. `vb.engine_verify` reads the asset back inside the engine and renders it there.
- **Jointed props:** rig, skinning and named animation clips, such as a crate with an opening lid.
- **AI-generated meshes:** `vb.intake` imports GLB/OBJ/FBX files from 3D generators. It normalises scale and orientation and records licence and provenance. `clean` repairs the mesh, and the colour bake removes baked-in light.
- **Undo and safety:** each run is a transaction. `atomic=True` keeps the whole run back until everything passes, and `vb.rollback` takes it back.

Four example assets are in `examples/game_assets/`. Results and beauty renders are in [docs/beispiel-assets.md](docs/beispiel-assets.md).

## Documentation

The detailed documentation is in German (English contributions are welcome). The skill files for the model are in English.

| Topic | File |
|---|---|
| Design and architecture | [docs/entwurf.md](docs/entwurf.md) |
| Geometry, UVs, protection of manual work | [docs/geometrie.md](docs/geometrie.md) |
| Bakes | [docs/bake.md](docs/bake.md) |
| Texturing | [docs/texturierung.md](docs/texturierung.md) |
| LODs and collision | [docs/lod-kollision.md](docs/lod-kollision.md) |
| QA and calibration | [docs/qa.md](docs/qa.md), [docs/kalibrierung.md](docs/kalibrierung.md) |
| Reference comparison | [docs/referenz.md](docs/referenz.md) |
| Unreal and Godot | [docs/engines.md](docs/engines.md) |
| AI mesh intake | [docs/intake.md](docs/intake.md) |
| Permissions and execution log | [docs/rechte.md](docs/rechte.md) |
| Runs that need real hardware | [docs/auf-dem-pc.md](docs/auf-dem-pc.md) |
| For the model | [skills/blender/SKILL.md](skills/blender/SKILL.md), [skills/blender/reference/](skills/blender/reference/) |

## Environment variables

| Variable | Meaning |
|---|---|
| `VIBEBLEND_BLENDER` | Path to the Blender executable for headless starts |
| `VIBEBLEND_PYTHON` | Python with `bpy` installed, as an alternative to Blender |
| `VIBEBLEND_PORT` | Fixed port. Without it, VibeBlend tries 9877 (GUI), then 9878 (headless). |
| `VIBEBLEND_AUTOLAUNCH=0` | Never start headless Blender automatically |
| `VIBEBLEND_FILE` | .blend file that the headless start opens |
| `VIBEBLEND_TOKEN` | Shared token. It must match the add-on preferences. |
| `VIBEBLEND_TIER`, `VIBEBLEND_ALLOW` | Permission tier (`read`, `scene`, `files`) and allowed folders, see [docs/rechte.md](docs/rechte.md) |
| `VIBEBLEND_LOG=0`, `VIBEBLEND_LOG_DIR` | Turn off the execution log, or move it to another folder |
| `VIBEBLEND_GPU=0`, `VIBEBLEND_NO_GPU=1` | Keep Cycles on the CPU, or render views without OpenGL |
| `VIBEBLEND_TIMEOUT` | Seconds per call (default 600). After that, a hung headless Blender is restarted. |
| `VIBEBLEND_AUTOCHECK=0` | Turn off the automatic check after each call |
| `VIBEBLEND_CACHE`, `VIBEBLEND_OFFLINE=1` | Cache folder for Poly Haven downloads, or block those downloads |
| `VIBEBLEND_UE`, `VIBEBLEND_GODOT`, `VIBEBLEND_ENGINE_HOME` | Unreal folder, Godot executable, and the folder for the engine test projects |
| `VIBEBLEND_GLTF_VALIDATOR` | Path to the Khronos glTF Validator, if installed. VibeBlend never downloads it. |

## Security

VibeBlend runs arbitrary Python code inside Blender. That is its purpose. Keep these points in mind:

- The server listens only on `127.0.0.1`. **Do not expose the port to a network.**
- The HTTP endpoint rejects foreign browser origins, which protects against DNS rebinding and against websites.
- You can set an optional token.
- Permission tiers can limit what code may do.
- The execution log stores the code it runs, including any paths or tokens in that code.

See [SECURITY.md](SECURITY.md) for how to report a vulnerability.

## Tests

```bash
VIBEBLEND_BLENDER=/path/to/blender python tools/run_tests.py -j 3
```

`tools/run_tests.py` runs one process per test class, longest first. The last full run was on Windows 11 with Blender 5.2.2, without a GPU. It ran 1183 tests: two failed, both were fixed and the affected classes passed on a re-run.

Earlier versions ran green headless on Linux with Blender 4.2.23, 4.5.17, 5.0.1, 5.1.2, 5.2.5 and 5.3.0.

Some tests are skipped without extra setup:

- **Engine live tests** need `VIBEBLEND_UE` and `VIBEBLEND_GODOT`.
- **The Godot script lint** needs `pip install gdtoolkit`.

There is no CI; tests run locally. More in [CONTRIBUTING.md](CONTRIBUTING.md).

## Roadmap and contributing

- [ROADMAP.md](ROADMAP.md): what is done, what still needs verification on real hardware, and what comes next.
- [CONTRIBUTING.md](CONTRIBUTING.md): setup, tests, conventions.
- [CHANGELOG.md](CHANGELOG.md): changes per version (German).

## Acknowledgements

Some features started as ideas from other open-source Blender AI projects. Only the ideas were taken: their code was read, never run or copied. [docs/uebernahmen.md](docs/uebernahmen.md) lists sources and licences. Textures, HDRIs and the calibration corpus come from [Poly Haven](https://polyhaven.com) (CC0).

## License

GPL-3.0-or-later, like Blender itself (add-ons that import `bpy` must be GPL-compatible). See [LICENSE](LICENSE).
