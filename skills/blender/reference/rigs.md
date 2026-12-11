# Jointed props (kind='jointed', phase 13.1)

One bone per rigid group (lids, doors, levers), no soft skinning.

## Flow

```python
# no-test
vb.asset('#Crate', kind='jointed', merge='all',
         rigid_groups={'body': ['Body'], 'lid': ['Lid']},
         joints={'lid': {'parent': 'body', 'pivot': 'Hinge', 'axis': 'x', 'limits': (-110, 0)}})
vb.finalize('#Crate')   # plan, rig (SKEL_Crate), skin, merge, export: SK_Crate
vb.animate('SKEL_Crate', 'pose.bones["lid"].rotation_euler', {1: (0,0,0), 30: (-90,0,0)}, action='Crate_Open')  # degrees; one call per clip, name = <Asset>_<Clip>
vb.finalize('#Crate')   # animation step samples the clip, export writes it
```

- `kind='jointed'` and `joints=` are both required. Refused: `joints=` on another kind, fewer than 2 groups, not exactly one group without a joint (it becomes bone `root`), parent loops, several meshes (use `merge='all'`).
- Joint keys (all required): `parent` (rigid group), `pivot` (empty name or origin/base/center; bone head), `axis` (x/y/z in the pivot frame), `limits` (degrees, low < high).
- `vb.rig(target, mode='rigid', root='root')` builds `SKEL_<Asset>` and the pose limits. `vb.skin` gives every part weight 1.0 on its group's bone. `vb.animation(target, actions=None, loop=None, fps=None)` turns actions into clips.
- Clips: actions `<Asset>_<Clip>` on `SKEL_<Asset>`, pose-bone keys only (other channels refused). Loop = the Cyclic flag unless `loop=` is given.
- Re-running `rig` keeps the active action; `vb.rollback` restores the weights; `vb.clear` removes orphan clips but keeps the actions of kept objects.
- Frame, active action and pose are restored after every step. Stops: Edit mode; a hand-edited `SKEL_<Asset>` is `edited` (kept; `force=['SKEL_<Asset>']` replaces it).

## Not in 13.1

| later | what |
|---|---|
| 13.2 | `mode='authored'`, `armature=`, `skin(mode='authored'\|'transfer')` |
| 13.3 | `influences_4` check (rigid has one influence, so it cannot run yet) |
| 13.4 | `animation(root_motion=True)` |

No LODs and no authored collision for jointed props. No automatic rigging.

## Files per engine

| engine | files |
|---|---|
| Unreal | `SK_<Asset>.fbx` (skeleton `root` -> children, no extra `Armature` bone, scale 1), `AS_<Asset>_<Clip>.fbx` per clip; Unreal builds the Physics Asset |
| Godot | one GLB with skin and clips; `vb_post_import.gd` sets loops and attaches markers with `BoneAttachment3D` |

`vb.engine_verify` compares skeleton, poses, triangles, slots. Unreal without pose API: `meta warn (poses unavailable: only bone count checked)`. Skeletal Unreal runs are meta only (no views).

## Checks

| id | fix |
|---|---|
| rig.root | one root bone, named like `root=`: `vb.rig(..., force=['SKEL_X'])` |
| rig.names | letters, digits, `_`, `-`; unique ignoring case |
| skin.unweighted, skin.normalized, skin.rigid | `vb.skin('#X', force=['SK_X'])` |
| anim.range (warn) | key inside `limits`, rotate about `axis` only |
| anim.loop (warn) | equal first and last pose, or `loop=False` |

## Versions

Tested with Blender 5.2.2. From 4.4 actions go through `compat` (slots). 4.2 and 4.3 are untested.
