"""Public game-asset commands, exported into vb (vb.asset, vb.game_profile, ...). One short line per call."""
from . import asset as _asset
from . import intake as _intake
from . import profile as _profile
from . import status as _status
from . import step as _step

__all__ = ["asset", "game_profile", "status", "rollback", "plan", "pivot", "rig", "skin", "animation", "hardsurface", "intake", "clean", "highpoly", "lowpoly", "freeze", "unwrap", "bake", "texture", "paint", "merge", "lod", "collision", "export_game", "engine_verify", "finalize", "finalize_all", "cancel", "qa", "qa_waive", "qa_view", "ref_compare", "adopt"]


def asset(target, **config):
    """Declare/configure a game asset ('#Collection' or 'RootObject'). Keys: rigid_groups={group: [parts]},
    merge='all'|'none'|'material'|'collection'|{mesh: [parts]}, pivots={mesh: 'origin'|'base'|'center'|EmptyName}, texsets={set: [meshes]}, plus profile keys
    (engine, platform, camera, importance, workflow, texel, res, margin_px). kind='jointed' + joints={group:
    {parent, pivot, axis, limits}}: rigid groups as bones, one SK_ mesh. A nested asset (a sub-collection or
    child root with its own config) is not part of this one, unless inputs=['#Sub'] takes its objects in as parts.
    Only given keys become explicit."""
    a = _asset.resolve(target)
    config, bad = _asset.unknown_config(config)
    a.set(**config) if config else a.register()
    names = {a.part_name(p) for p in a.parts}
    groups = a.config.get("rigid_groups") or {"all": sorted(names)}
    unknown = sorted({n for v in groups.values() for n in v} - names)
    merge = a.config.get("merge", "all")
    if isinstance(merge, dict):
        unknown += sorted({n for v in merge.values() for n in v} - names - set(unknown))
    meshes = a.meshes()
    line = f"asset {a.name}: {len(a.parts)} parts, {len(groups)} groups, merge {len(meshes)} meshes"
    if merge in ("material", "collection"):  # generated names: pivots/texsets refer to them
        line += f" ({', '.join(meshes)})"
    if unknown:
        line += f"; unknown parts: {', '.join(unknown)}"
    if a.conflicts:
        line += f"; conflict: shared with another asset: {', '.join(a.conflicts)}"
    bad_in = _asset.bad_inputs(a)
    if bad_in:
        line += "; " + bad_in
    errs = _profile.validate(a.config)
    if errs:
        line += "; " + "; ".join(errs)
    if bad:
        line += "; " + bad
    return line


def game_profile(**kw):
    """File-wide target profile (defaults for every asset): engine, platform, camera, importance, workflow, texel,
    res, margin_px, merge, nanite. No args: show it."""
    if "kind" in kw:
        return "game_profile: kind is an asset setting: vb.asset('#Name', kind='jointed')"
    kw, bad = _asset.unknown_config(kw)
    d = _profile.set_file_profile(**kw) if kw else _profile.file_profile()
    eff = _profile.resolve(d)
    errs = _profile.validate(eff)
    keys = ("engine", "platform", "camera", "importance", "workflow", "texel", "res")
    line = "game_profile: " + ", ".join(f"{k}={eff[k]}" for k in keys)
    return line + ("; " + "; ".join(errs) if errs else "") + ("; " + bad if bad else "")


def status(target):
    """Pipeline state of an asset: one line per step (todo/done/stale/edited/conflict/missing/failed)."""
    return _status.format(_asset.resolve(target))


def rollback(target, to=None, steps=1):
    """Undo the last step run(s) of one asset, or every run after the last run of step `to`. Every step counts:
    objects, modifiers, UVs, paint layers and params come back, a bake or texture run's maps too (a job of it
    still running is cancelled), and an export run writes back the files and manifest entry it replaced."""
    return _step.rollback(target, to=to, steps=steps)


def plan(target, **params):
    """Resolve parts, rigid groups, export meshes, pivots, collision, sockets, texture sets. Conflicts stop here."""
    return _step.run("plan", target, **params)


def pivot(target, force=None, dry_run=False):
    """Pivot per export mesh from pivots={mesh: 'origin'|'base'|'center'|EmptyName} (default origin = first
    part's origin). base/center use the parts' bounding box in the first part's rigid frame, so the pivot moves
    with its rigid group."""
    return _step.run("pivot", target, force=force, dry_run=dry_run)


def rig(target, mode="rigid", armature=None, root="root", force=None):
    """Jointed props (kind='jointed'): SKEL_<Asset>, an armature with one bone per rigid group (name = group, parent
    and pivot from joints=, root group = bone `root`), pose limits on the joint axis. The parts are weighted rigidly
    to their bone by skin. A re-run keeps the active action. mode='authored' / armature= come later (13.2)."""
    a = _asset.resolve(target)
    if a.kind != "jointed":  # before any ledger write: a refused step would leave a failed record
        return f"rig {a.name}: only for kind='jointed'"
    if mode != "rigid":
        return f"rig {_asset.resolve(target).name}: mode={mode!r}: only 'rigid' (mode='authored' arrives in 13.2)"
    if armature is not None:
        return f"rig {_asset.resolve(target).name}: armature= arrives in 13.2 (13.1 builds the bones from the rigid groups)"
    return _step.run("rig", target, force=force, mode=mode, root=root)


def skin(target, mode="rigid", source=None, max_influences=4, smooth=1, force=None):
    """Jointed props: weights on SK_<Asset>. mode='rigid': every part of a rigid group gets weight 1.0 on that
    group's bone (vertex groups named like the bones, modifier VB_Armature). max_influences and smooth are stored but do
    not reach the engines yet (the export uses 4 influences; this changes in 13.2). mode='authored'|'transfer' and
    source= come later (13.2)."""
    a = _asset.resolve(target)
    if a.kind != "jointed":
        return f"skin {a.name}: only for kind='jointed'"
    if mode != "rigid" or source is not None:
        return f"skin {a.name}: only mode='rigid' (mode='authored'|'transfer' and source= arrive in 13.2)"
    return _step.run("skin", target, force=force, mode=mode, max_influences=max_influences, smooth=smooth)


def animation(target, actions=None, loop=None, root_motion=False, fps=None, force=None):
    """Jointed props: the actions <Asset>_<Clip> on SKEL_<Asset> (or the names in actions=) become clips. They may key
    pose bones of the rig only. loop: None = the action's Cyclic flag, True/False for all, {clip: bool}; fps: None =
    the scene's. Each clip is sampled at start, middle and end for the engine comparison; frame, active action and
    pose stay as they were. root_motion=True comes later (13.4)."""
    a = _asset.resolve(target)
    if a.kind != "jointed":
        return f"animation {a.name}: only for kind='jointed'"
    if root_motion:
        return f"animation {a.name}: root motion arrives in 13.4"
    odd = (None if actions is None or isinstance(actions, str) or (
               isinstance(actions, (list, tuple)) and all(isinstance(x, str) for x in actions))
           else "actions must be an action name or a list of names")
    odd = odd or (None if fps is None or (isinstance(fps, (int, float)) and not isinstance(fps, bool) and fps > 0)
                  else "fps must be a positive number")
    odd = odd or (None if loop is None or isinstance(loop, bool) or (
                      isinstance(loop, dict) and all(isinstance(v, bool) for v in loop.values()))
                  else "loop must be True, False or {clip: bool}")
    if odd:
        return f"animation {a.name}: {odd}"
    from .steps import animation as _anim
    bad = _anim.problem(a, actions)
    if bad:
        return f"animation {a.name}: {bad}"
    return _step.run("animation", target, force=force, actions=actions, loop=loop, root_motion=root_motion, fps=fps)


def hardsurface(target, force=None, **params):
    """Midpoly parts: smooth by angle + bevel (width: 4 px at the design camera or 1.5% of the part, at most 30% of
    its thinnest side, 1..25 mm; segments from the silhouette error, angle=30) + weighted normals by face strength
    (flat faces keep exactly flat normals, only the chamfer shades round), as modifiers on the source. Hand-edited
    modifier values are kept and adopted."""
    return _step.run("hardsurface", target, force=force, **params)


def intake(path, name=None, dims=None, height_m=None, up=None, front=None, kind=None, tool=None, license=None):
    """Import an AI-generated GLB/OBJ/FBX as asset '#Name' (name or file stem): one mesh in metres, upright, pivot at
    the base centre, transforms applied (front -Y only with front=; 'auto' never turns it). Size: height_m, dims
    (number = longest side, or x, y, z of the normalised frame, after up/front), else the file, else a size table by
    name (unit-cube exports). up/front name axes as imported ('auto' keeps the file's up); kind
    'hardsurface'|'organic'; tool and license are recorded. Reads files only, never starts a generator. Vertex
    colours are kept; dropped layers are listed in the line. The same file again re-normalizes in place; what the
    call omits (size, up, front, kind) stays as the record has it, dims='file' takes the file's own size back."""
    return _intake.intake(path, name=name, dims=dims, height_m=height_m, up=up, front=front, kind=kind, tool=tool,
                          license=license)


def clean(target, force=None, **params):
    """Intake assets only: the cleaned high <Part>_clean per part, the import untouched. Welds the triangle soup,
    turns faces outward, counts non-manifold edges and points (open borders are holes_left). Params: fragments,
    internal, holes_mm, remesh, max_tris. One line; the numbers are in the step's record."""
    return _step.run("clean", target, force=force, **params)


def highpoly(target, force=None, **params):
    """highlow parts: register an authored <Part>_high (+ floaters <Part>_high_<x>, or pairs=) or build one:
    method='subd' (support bevel + subdivision level=2), 'remesh' (voxel remesh + polish, rounds edges) or 'source'
    (the source is the high, e.g. a sculpt or scan; lowpoly reduces it) or 'intake' (the cleaned AI import <Part>_clean,
    vb.clean), also {part: method}."""
    return _step.run("highpoly", target, force=force, **params)


def lowpoly(target, force=None, **params):
    """highlow parts: the low per part, compared with the profile's triangle recommendation. Default: the source
    with its hardsurface modifiers, or an authored <Part>_low. reduce=True (or {part: True|tris}, always for
    highpoly method='source'): <Part>_reduced, the high decimated to the coarsest mesh within max_px pixels at the
    design camera (default: the platform's silhouette error) or to the given triangles; freeze bakes onto it."""
    return _step.run("lowpoly", target, force=force, **params)


def freeze(target, force=None, uv=None, dry_run=False):
    """Bake mesh per part: evaluated source, triangulated once, world placement. Baked and exported as-is.
    uv='transfer' carries the old bake meshes' UVs (hand-moved islands too) over the surface onto the new ones; faces
    without a unique match stop it safely (force=['Body_bake'] re-unwraps that mesh instead)."""
    return _step.run("freeze", target, force=force, uv=uv, dry_run=dry_run)


def unwrap(target, layout=None, force=None, paint=None, **params):
    """Seams (sharp edges, angle, box charts) + angle-based unwrap + joint packing per texture set; reports achieved
    px/m against the target (texel='auto': design camera px/m x importance). res='auto' picks the smallest
    power-of-two texture (square or 2:1, capped at the platform maximum: then a warning lists the alternatives);
    res=[w, h] packs with isotropic texels; udim=True (Unreal only) spreads whole parts over tiles at one density
    (bake, texture, merge and export then work per tile: tiled images, T_<..>_<Map>.1001.png).
    layout=<function(objs)> applies and registers a named reference layout ('auto' goes back). A new layout under
    paint layers is a conflict unless paint='transfer'."""
    if callable(layout):
        from .steps import unwrap as _u
        _u.LAYOUTS[layout.__name__] = layout
        params["layout"] = layout.__name__
    elif layout is not None:
        params["layout"] = layout
    if paint is not None:
        params["paint"] = paint
    return _step.run("unwrap", target, force=force, **params)


def adopt(name):
    """Accept a hand-edited VibeBlend output (e.g. 'Body_bake' after moving islands): the steps that made it keep it
    (freeze/highpoly only re-place it, unwrap packs the rest around its pinned islands) and report locked, or frozen
    once their inputs change. force=['Body_bake'] on a step regenerates it."""
    return _step.adopt(name)


def qa(target, fix=None, max_iter=3, budget_s=None):
    """Checks for the current state (topology, pivot, shading, silhouette, budget, naming, collision, size; UVs
    after unwrap; bakes after bake): one line when clean, else <= 12 lines with stable ids; later runs report
    new/fixed/left. Checks of steps that did not run yet wait. fix='safe' applies the findings' corrections as
    parameter changes (earliest step first, at most max_iter rounds, never over protected outputs) and reruns the
    affected steps; a bake job past budget_s pauses it until the next call."""
    from . import checks
    return checks.qa(_asset.resolve(target), fix=fix, max_iter=max_iter, budget_s=budget_s)


def qa_waive(finding_id, reason):
    """Mark a finding as intended (it is no longer reported)."""
    from . import checks
    return checks.waive(finding_id, reason)


def qa_view(finding_id, target=None):
    """Marked 256 px crop of the spot a finding of the last vb.qa names: caption + file path (one line when the id
    is unknown or fixed). The image itself: the view tool with mode='qa', target='<finding id>'."""
    from . import qaview
    return qaview.crop(finding_id, target)["text"]


def ref_compare(target, ref, res="4k"):
    """Measure the asset against a reference prop (Poly Haven id or .glb/.gltf/.fbx/.obj): one line of ratios ours /
    reference for silhouette, size, triangles, texel density and normal detail (docs/referenz.md)."""
    from . import refcompare
    return refcompare.compare(target, ref, res)


def cancel(job_id):
    """Stop a background job (bake); its results are never released."""
    from . import worker
    return worker.cancel(job_id)


def bake(target, maps=None, budget_s=None, force=None, **params):
    """Bake maps in the background worker, one unit per map and part (AO per rigid group): maps=None is
    ('ao', 'position'); also 'normal', 'curvature', 'thickness', 'id', 'basecolor', 'metallic', 'roughness', 'height'
    (highlow relief: the high's distance from the low, for vb.texture(height=True)).
    delight=None|'auto'|0..1 (AI colour: divide out baked-in light; docs/intake.md).
    samples=64 (AO), supersample=None (2x up to 2048), margin_px=res/128, ao_distance=10% of the largest part.
    Waits up to budget_s (default 25 s), else returns the job line; calling again resumes the same job.
    vb.cancel(job_id) stops it. Details: docs/bake.md."""
    if maps is not None:
        params["maps"] = [maps] if isinstance(maps, str) else list(maps)
    if budget_s is not None:
        params["budget_s"] = budget_s
    return _step.run("bake", target, force=force, **params)


def texture(target, materials=None, budget_s=None, force=None, **params):
    """Game textures from material presets (wood, painted_metal, steel, iron, rope, plastic, rubber, glass, stone, concrete, plaster, fabric, leather, ceramic) with procedural
    layers on the bakes (wear on convex edges, dirt in AO, scratches, grain, detail normals): materials={material or
    part name: preset or {'preset': .., 'color': (r, g, b) linear, 'wear': 0.5, ..}}; a part name wins. 'emission'
    (r, g, b) and 'emission_strength' make a slot glow (Emissive map); 'texture': a Poly Haven id as the base layer
    (photo colour, roughness, displacement at real size; the layers above stay); height=True adds a Height map (the
    'height' bake plus the presets' detail height). See-through: 'alpha' (0-1), 'alpha_mode' ('opaque', 'mask' with
    'alpha_cutoff', 'blend'; one mode per texture set, else the step stops: give the part its own set). Own layers
    on top: 'layers': [{'mask': 'smoothstep(0.7, 0.9, up)
    * noise(5)', 'color': (0.1, 0.3, 0.05), 'roughness': 0.9}] (mask expression over ao, cavity, convex, height, up,
    x, y, z, wear, grip ...). Hands wear the surface around *Handle*/*Grip* empties ('grip', 'grips'). Background job
    like bake (budget_s); merge then uses the result before the baked maps. Details: docs/texturierung.md."""
    if materials is not None:
        params["materials"] = materials
    if budget_s is not None:
        params["budget_s"] = budget_s
    return _step.run("texture", target, force=force, **params)


def paint(target, path=None, map="BaseColor", texset="main", tile=1001, adopt=False):
    """Register an image (PNG with alpha, painted on the current UV layout) as a paint layer: merge lays it over
    map ('BaseColor', 'Normal', 'ORM') of texset; with UDIM on tile (1001, 1002, ...: the image covers that tile's
    0-1 square). A later new layout is a conflict unless vb.unwrap(..., paint='transfer') moves the layers (UDIM:
    onto the tiles their triangles moved to, one layer per tile; docs/texturierung.md).
    adopt=True: painting straight into the merged maps (T_<Asset>_<Map>, backed up while merge reports it edited)
    becomes layers of the changed texels (UDIM: one per painted tile), then merge runs again."""
    import os
    from . import ledger as _ledger
    from . import paint as _paint
    a = _asset.resolve(target).register()
    if adopt:
        return _paint_adopt(a)
    if path is None:
        return f"paint {a.name}: give the image path, or adopt=True for painting in the merged maps"
    if map not in _paint.MAPS:
        return f"paint {a.name}: map must be one of {', '.join(_paint.MAPS)}"
    if not os.path.isfile(path):
        return f"paint {a.name}: no file {path}"
    if _status.state(a, "unwrap") not in _step.SATISFIED:
        return f"paint {a.name}: needs unwrap ({_status.state(a, 'unwrap')})"
    uv = ((_ledger.current().step(a.uid, "unwrap") or {}).get("data") or {}).get("uv", {}).get(texset)
    if not uv:
        return f"paint {a.name}: no texture set {texset!r}"
    n_tiles = int(uv.get("tiles") or 1)
    try:
        k = int(tile) - 1001
    except (TypeError, ValueError):
        k = -1
    if not 0 <= k < n_tiles:
        return (f"paint {a.name}: tile must be 1001" + (f"..{1000 + n_tiles}" if n_tiles > 1 else "")
                + f" ({texset} has {n_tiles} UDIM tile{'s' if n_tiles != 1 else ''}), not {tile!r}")
    lay = _paint.add_layer(a, texset, map, path, uv["hash"], uv["res"][0], tile=k)
    n = len(_paint.layers(a, texset))
    on = f"{texset}, tile {1001 + k}" if n_tiles > 1 else texset
    return (f"paint {a.name}: layer {lay.name} on {map} ({on}), bound to the current UV layout; "
            f"{n} layer{'s' if n != 1 else ''}, merge lays them on top")


def _paint_adopt(a):
    from . import ids as _ids
    from . import ledger as _ledger
    from . import paint as _paint
    from . import protect as _protect
    made, notes = _paint.adopt_edits(a)
    rec = _ledger.current().step(a.uid, "merge") or {}
    force = []  # still marked edited only by the painted images (an original saved over): released, it is a layer now
    left = set(_paint.painted(a)) - {img for img, _lay, _n in made}
    for final, info in (rec.get("outputs") or {}).items() if not left else ():
        o = _ids.find(info["uid"])
        e = _protect.provenance(o).get("merge") if o is not None else None
        if e and made and [f for f in e["fp"] if _protect.fingerprint(o, [f])[f] != e["fp"][f]] == ["materials"]:
            force.append(final)
    head = (f"paint {a.name}: " + ", ".join(f"{img} -> layer {lay} ({n} texels)" for img, lay, n in made)
            if made else f"paint {a.name}: no painting in the merged maps")
    out = [head] + notes
    if made or force:
        out.append(_step.run("merge", a, force=force or None))
    return "\n".join(out)


def merge(target, force=None, **params):
    """Export meshes from the plan: parts joined without welding (normals, UVs, triangulation exact) in pivot
    space, one game material per texture set (BaseColor, Normal, ORM with the baked AO)."""
    return _step.run("merge", target, force=force, **params)


def lod(target, lods=None, force=None, **params):
    """LOD levels per export mesh with a bounded image error: lods='auto' (up to 3), a number, or 'none';
    lod_ratio=0.5 per level, lod_min_tris=64. Seams, hard edges and borders keep their corners, normals come from
    LOD0; each level gets the screen size at which its measured error shows with the platform's silhouette pixels
    (pc 0.5 px, mobile 1 px). Authored <mesh>_LOD1, _LOD2 ... replace the automatic levels. Details:
    docs/lod-kollision.md."""
    if lods is None:
        from .steps.lod import requested
        lods = requested(_asset.resolve(target)) or "auto"
    params["lods"] = lods
    return _step.run("lod", target, force=force, **params)


def collision(target, collision=None, force=None, **params):
    """Collision bodies per export mesh: 'auto' (default: one convex hull, per part when the parts fill under 60 %
    of it, convex pieces when the bodies are still mostly air), 'box', 'convex', 'parts', 'decompose' (convex pieces
    of a concave mesh, up to 8), 'none', or {mesh: mode}; coll_max_verts=32. Authored UCX_<mesh>... (or <part>-col) always win.
    Hidden working objects <mesh>_col_NN; export_game names them UCX_<mesh>_NN. Details: docs/lod-kollision.md."""
    if collision is None:
        from .steps.collision import requested
        collision = requested(_asset.resolve(target)) or "auto"
    params["collision"] = collision
    return _step.run("collision", target, force=force, **params)


def export_game(target, engine=None, out=None, force=None, dry_run=False, compress=None):
    """Export for an engine (default from the profile): unreal = one FBX per export mesh with its UCX_/SOCKET_ and
    textures (+ T_*_Normal_DX.png), godot = one GLB (y-up, embedded textures, -convcolonly collision). Reimport and
    file checks (dims, tris, slots, UVs, collision, sockets, normals, tangents) must pass before anything is
    published to out (default <blend dir>/export/<engine>/<Asset>/) with manifest.json. Texture compression per
    map from the asset config (vb.asset(..., compress={'ORM': 'high'})) or this call's compress= (maps BaseColor, Normal, ORM, Emissive,
    Height; quality normal|high). compress re-runs only the export; platform and other profile keys re-run the
    whole pipeline (vb.finalize)."""
    call = {}
    if engine is not None:
        call["engine"] = engine
    if out is not None:
        call["out"] = out
    if compress is not None:
        call["compress"] = compress
    return _step.run("export", target, force=force, dry_run=dry_run, **call)


def finalize(target, budget_s=None, atomic=False, dry_run=False):
    """Run the whole pipeline (plan .. export, the steps that apply) in order; done steps cost nothing, so it is
    also the way to bring an asset up to date after a change. Ends with a vb.qa report (advice, never blocking).
    Bake/texture jobs get what is left of budget_s (default 60 s): past it the job line comes back and calling again
    resumes the same run (vb.cancel(job) ends it). Output: 1 line when nothing changed, else <= 15 lines.
    atomic=True: all or nothing - a failure, conflict or cancelled job undoes the whole run (state before it is
    back, the last export stays published); an open run survives save/load, vb.rollback(target) discards it.
    dry_run=True: which steps would run. Engine checks stay separate: vb.engine_verify."""
    from . import finalize as _fin
    return _fin.finalize(target, budget_s=budget_s, atomic=atomic, dry_run=dry_run)


def finalize_all(targets=None, budget_s=None):
    """Run vb.finalize for several assets (default: all registered in the scene) with one shared budget, then check
    the set for consistency (texel density, units, pivot convention, export names). One line per asset; a job line
    means: call again."""
    from . import finalize as _fin
    return _fin.finalize_all(targets=targets, budget_s=budget_s)


def engine_verify(target, engine=None, renderers=None, budget_s=None, force=None, **params):
    """Check the published export in a persistent test project of the engine (default from the profile): meta
    (bounds, triangles, UVs, slots, sockets, collision, pose) and material (render vs Blender references under
    grazing lights, a highlight from the camera for roughness/metallic; Godot: forward_plus and mobile) and channels (substitute unlit material: basecolor, world
    normal, roughness, metallic, ao and silhouette vs Blender; the why names swapped ORM channels, sRGB, a flipped
    green channel). Fully verified = all three pass. Background job: waits up to budget_s (default 25 s), calling
    again resumes. No renders while a fullscreen app runs (material and channels skipped). Engines: VIBEBLEND_UE,
    VIBEBLEND_GODOT, else searched."""
    call = dict(params)
    if engine is not None:
        call["engine"] = engine
    if renderers is not None:
        call["renderers"] = list(renderers)
    if budget_s is not None:
        call["budget_s"] = budget_s
    return _step.run("engine_verify", target, force=force, **call)
