# VibeBlend benchmark

`VibeBlend 1.0.0 | Blender 4.0.2 | GUI | file: (unsaved) | python 3.12.3`

Token estimates: text ≈ chars/4, images ≈ w·h/750. Lower is better.

| Task | VibeBlend | Naive | Saving | How measured |
|---|---:|---:|---:|---|
| MCP tool schemas (6 tools) | 542 | – |  | loaded lazily by Claude Code's tool search |
| MCP server instructions | 382 | – |  | loaded at session start |
| Scene overview, 45 objects | 742 | 6523 | 89% | naive = JSON dump of the same fields (indent=2) |
| Verify one edit | 28 | 763 | 96% | diff in the result vs. re-reading the (already compact) scene |
| Write shader graph (noise→ramp→BSDF) | 42 | 191 | 78% | node DSL vs. equivalent bpy code |
| Read shader graph | 88 | – |  | DSL dump, round-trippable |
| Error feedback (typo) | 40 | 49 | 18% | naive traceback has no fix hint: usually costs an extra dir()/docs round trip |
| Visual check (512x288 JPEG) | 197 | 1533 | 87% | naive = full-HD screenshot (after API downscaling) |
| 4 views in one image (quad) | 262 | 6132 | 96% | naive = 4 separate full-HD screenshots |

| Latency (median) | ms |
|---|---:|
| exec round trip (`1+1`) | 5.7 |
| exec + scene diff (45 objects) | 136.2 |
| scene overview | 6.1 |
| api lookup (node sockets) | 129.0 |
| view 512 px | 324 |
