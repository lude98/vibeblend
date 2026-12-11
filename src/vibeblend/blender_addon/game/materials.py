"""Material presets for the texture step (spec 11): one flat dict of layer parameters per preset, colours linear.

vb.texture('#Crate', materials={'Wood': 'wood', 'Bracket': {'preset': 'steel', 'wear': 0.6}}): keys are source
material names or part names, values a preset name or a dict with 'preset' and overrides of the keys below.

Layers (texgen.generate): base colour with variation over three scales (color, color_var: the relative spread of
the linear colour) and wood grain (grain, grain_spacing, grain_axis); fade: sun-bleached upward faces; roughness
over three scales (roughness, rough_var: its spread); brushed: fine streaks along the piece's longest axis; edge wear
along the mesh's own convex edges and corners and the curvature bake's (wear: how much, wear_width: how far it
reaches in metres, wear_*: the material under the coat or the polished edge; chip: how deep a worn spot sinks, in
units of depth); dirt in AO cavities, along inside corners (dirt_width metres) and towards the floor (dirt,
dirt_*), dust on upward faces (dust, dust_color) and smudges (handling marks, dried water: mostly gloss), both
shares of dirt; rust in cavities (rust, rust_*); scratches in clusters, mostly a change of gloss (scratches,
scratch_*; scratch_len: the longest in metres, wood 8 cm, others 12 cm); detail height (depth in metres, dents)
that becomes the fine normal map. scale stretches every pattern, seed varies it. piece_var: each connected piece
(board, plank) its own tone, up to +-piece_var; edge_dirt: grime along convex edges (handled, weathered). grip:
hands wear the surface around grip points (polished, the material under the coat shows, no dirt) within grip_radius
metres; the points are the asset's empties named like *Handle* or *Grip* (SOCKET_Handle), or grips: [empty name or
(x, y, z) world] in place of them. emission (linear r, g, b) times emission_strength makes the material glow (a
lamp's glass, a display, an LED): the texture set gets an Emissive map; dirt, rust, worn spots and scratches cover
or remove the glowing surface. An overridden color carries the preset's wear_color and scratch_color along (same
ratio per channel) unless they expose another material (wear_metallic != metallic: metal under paint). texture: a
Poly Haven texture (id or search words) as the base layer instead of the procedural base colour, variation and grain:
its colour, roughness, metallic and displacement (texture_depth: metres from black to white) projected over the world
position at its real tile size times texture_scale; the layers above stay. layers: the preset's own layers on top,
in order: [{'mask': expression, 'color', 'roughness', 'metallic' (0/1), 'height' (m), 'opacity'}]; the mask is an
expression over the texel inputs (ao, cavity, curvature, convex, x, y, z, height above the floor, up, nx, ny, nz,
wear, grip, edge: metres to the nearest convex edge) with numbers, + - * / **, comparisons and noise(cycles per m[,
seed]), smoothstep, step, clip, mix, min, max, abs, sin, cos, e.g. 'smoothstep(0.7, 0.9, up) * noise(5)' (moss on
top)."""
import difflib

DEFAULT = {
    "color": (0.5, 0.5, 0.5), "color_var": 0.08, "roughness": 0.5, "rough_var": 0.04, "metallic": 0.0,
    "grain": 0.0, "grain_spacing": 0.004, "grain_axis": "auto",
    "wear": 0.3, "wear_color": (0.6, 0.6, 0.6), "wear_roughness": 0.45, "wear_metallic": 0.0, "chip": 0.2,
    "wear_width": 0.005,
    "dirt": 0.3, "dirt_color": (0.05, 0.04, 0.03), "dirt_roughness": 0.85, "dirt_width": 0.012,
    "dust": 0.5, "dust_color": (0.32, 0.3, 0.27), "smudges": 0.5, "fade": 0.2,
    "rust": 0.0, "rust_color": (0.2, 0.075, 0.03),
    "scratches": 0.2, "scratch_color": (0.6, 0.6, 0.6), "scratch_roughness": 0.4, "scratch_metallic": 0.0,
    "scratch_len": 0.12, "depth": 0.0002, "dents": 0.3, "brushed": 0.0, "scale": 1.0, "seed": 0, "piece_var": 0.0,
    "edge_dirt": 0.0,
    "emission": (0.0, 0.0, 0.0), "emission_strength": 1.0, "grip": 0.5, "grip_radius": 0.08, "grips": None,
    "layers": None, "alpha": 1.0, "alpha_mode": "opaque", "alpha_cutoff": 0.5,
    "texture": None, "texture_scale": 1.0, "texture_depth": 0.002,
    "weave": 0.0, "weave_spacing": 0.002, "pores": 0.0, "pore_size": 0.0015,
}

PRESETS = {  # roughness and its spread from Poly Haven scans of the class (docs/texturierung.md, Kalibrierung)
    "wood": {"color": (0.30, 0.19, 0.105), "color_var": 0.3, "roughness": 0.72, "rough_var": 0.06,
             "grain": 0.45, "grain_spacing": 0.005, "wear": 0.35, "wear_color": (0.42, 0.29, 0.17),
             "wear_roughness": 0.8, "chip": 0.3, "wear_width": 0.007, "fade": 0.3,
             "dirt": 0.35, "dirt_color": (0.06, 0.045, 0.03), "scratches": 0.15, "scratch_len": 0.08,
             "scratch_color": (0.55, 0.42, 0.30), "scratch_roughness": 0.78, "depth": 0.00025, "dents": 0.35,
             "piece_var": 0.25, "edge_dirt": 0.45},
    "painted_metal": {"color": (0.11, 0.16, 0.2), "roughness": 0.52, "rough_var": 0.04, "color_var": 0.18,
                      "wear": 0.45, "wear_color": (0.47, 0.46, 0.45), "wear_roughness": 0.48, "wear_metallic": 1.0,
                      "chip": 0.5, "wear_width": 0.005, "dirt": 0.3, "smudges": 0.6, "fade": 0.3,
                      "scratches": 0.35, "scratch_color": (0.58, 0.58, 0.58), "scratch_roughness": 0.3,
                      "scratch_metallic": 1.0, "depth": 0.0001, "dents": 0.25},
    "steel": {"color": (0.56, 0.57, 0.58), "metallic": 1.0, "roughness": 0.4, "rough_var": 0.05, "color_var": 0.1,
              "wear": 0.5, "wear_color": (0.63, 0.63, 0.64), "wear_roughness": 0.25, "wear_metallic": 1.0,
              "chip": 0.0, "dirt": 0.25, "dirt_roughness": 0.8, "scratches": 0.4, "scratch_color": (0.66, 0.66, 0.67),
              "scratch_roughness": 0.28, "scratch_metallic": 1.0, "depth": 0.00008, "dents": 0.2, "brushed": 0.5,
              "fade": 0.0},
    "iron": {"color": (0.045, 0.042, 0.04), "roughness": 0.6, "rough_var": 0.06, "color_var": 0.12,
             "wear": 0.4, "wear_color": (0.53, 0.51, 0.49), "wear_roughness": 0.4, "wear_metallic": 1.0, "chip": 0.2,
             "dirt": 0.3, "rust": 0.35, "scratches": 0.3, "scratch_color": (0.55, 0.53, 0.5),
             "scratch_roughness": 0.35, "scratch_metallic": 1.0, "depth": 0.00015, "dents": 0.35, "fade": 0.1},
    "rope": {"color": (0.36, 0.27, 0.16), "color_var": 0.18, "roughness": 0.88, "rough_var": 0.04,
             "wear": 0.2, "wear_color": (0.45, 0.36, 0.24), "wear_roughness": 0.9, "chip": 0.0, "dirt": 0.4,
             "dirt_color": (0.07, 0.055, 0.035), "scratches": 0.0, "depth": 0.0002, "dents": 0.0, "smudges": 0.2},
    "plastic": {"color": (0.35, 0.35, 0.36), "roughness": 0.5, "rough_var": 0.03, "color_var": 0.04, "wear": 0.2,
                "wear_color": (0.42, 0.42, 0.43), "wear_roughness": 0.38, "wear_width": 0.004, "chip": 0.0,
                "dirt": 0.25, "fade": 0.25, "scratches": 0.3, "scratch_color": (0.45, 0.45, 0.46),
                "scratch_roughness": 0.62, "depth": 0.00006, "dents": 0.1},
    "rubber": {"color": (0.03, 0.03, 0.03), "roughness": 0.82, "rough_var": 0.04, "color_var": 0.2, "wear": 0.3,
               "wear_color": (0.05, 0.05, 0.05), "wear_roughness": 0.7, "wear_width": 0.004, "chip": 0.0,
               "dirt": 0.4, "dirt_color": (0.06, 0.05, 0.04), "dust": 0.25, "fade": 0.3, "scratches": 0.1,
               "scratch_color": (0.06, 0.06, 0.06), "scratch_roughness": 0.7, "depth": 0.0001, "dents": 0.15},
}

PRESETS["glass"] = {"color": (0.9, 0.92, 0.92), "roughness": 0.05, "rough_var": 0.01, "color_var": 0.02,
                    "alpha": 0.25, "alpha_mode": "blend", "wear": 0.0, "chip": 0.0, "dirt": 0.15, "dust": 0.4,
                    "smudges": 0.6, "scratches": 0.05, "scratch_roughness": 0.2, "dents": 0.0, "fade": 0.0}

PRESETS["stone"] = {"color": (0.22, 0.20, 0.18), "color_var": 0.4, "roughness": 0.73, "rough_var": 0.06,
                    "wear": 0.3, "wear_color": (0.38, 0.35, 0.31), "wear_roughness": 0.75, "chip": 0.3,
                    "wear_width": 0.008, "dirt": 0.4, "dirt_color": (0.05, 0.045, 0.04), "scratches": 0.1,
                    "scratch_color": (0.4, 0.37, 0.33), "scratch_roughness": 0.8, "depth": 0.0004, "dents": 0.4,
                    "piece_var": 0.1}
PRESETS["concrete"] = {"color": (0.33, 0.32, 0.30), "color_var": 0.2, "roughness": 0.85, "rough_var": 0.04,
                       "pores": 0.6, "pore_size": 0.002, "wear": 0.3, "wear_color": (0.42, 0.41, 0.39),
                       "wear_roughness": 0.85, "chip": 0.3, "wear_width": 0.008, "dirt": 0.4, "scratches": 0.1,
                       "scratch_color": (0.45, 0.44, 0.42), "scratch_roughness": 0.85, "depth": 0.0003,
                       "dents": 0.3}
PRESETS["plaster"] = {"color": (0.62, 0.60, 0.56), "color_var": 0.1, "roughness": 0.85, "rough_var": 0.03,
                      "wear": 0.3, "wear_color": (0.5, 0.47, 0.42), "wear_roughness": 0.9, "chip": 0.3,
                      "wear_width": 0.008, "dirt": 0.3, "scratches": 0.1, "scratch_color": (0.7, 0.68, 0.64),
                      "scratch_roughness": 0.88, "depth": 0.0002, "dents": 0.2}
PRESETS["fabric"] = {"color": (0.20, 0.22, 0.30), "color_var": 0.2, "roughness": 0.74, "rough_var": 0.05,
                     "weave": 0.8, "weave_spacing": 0.0015, "wear": 0.2, "wear_color": (0.28, 0.3, 0.38),
                     "wear_roughness": 0.92, "chip": 0.0, "dirt": 0.35, "dust": 0.5, "fade": 0.3,
                     "scratches": 0.0, "depth": 0.0002, "dents": 0.0}
PRESETS["leather"] = {"color": (0.12, 0.06, 0.03), "color_var": 0.2, "roughness": 0.52, "rough_var": 0.06,
                      "dust": 0.2, "fade": 0.1, "pores": 0.5, "pore_size": 0.0012, "wear": 0.4, "wear_color": (0.2, 0.11, 0.06),
                      "wear_roughness": 0.45, "chip": 0.0, "wear_width": 0.006, "dirt": 0.3, "scratches": 0.2,
                      "scratch_color": (0.2, 0.12, 0.07), "scratch_roughness": 0.5, "depth": 0.0002,
                      "dents": 0.15}
PRESETS["ceramic"] = {"color": (0.80, 0.79, 0.76), "color_var": 0.055, "roughness": 0.08, "rough_var": 0.02,
                      "dust": 0.05, "smudges": 0.1, "fade": 0.0, "wear": 0.3, "wear_color": (0.55, 0.45, 0.38), "wear_roughness": 0.8, "chip": 0.3,
                      "wear_width": 0.004, "dirt": 0.05, "scratches": 0.1, "scratch_color": (0.8, 0.79, 0.76),
                      "scratch_roughness": 0.3, "depth": 0.00005, "dents": 0.0}

COLOURS = {k for k in DEFAULT if k == "color" or k.endswith("_color")} | {"emission"}
AXES = ("auto", "x", "y", "z")
ALPHA_MODES = ("opaque", "mask", "blend")


def _suggest(name, options):
    close = difflib.get_close_matches(str(name), sorted(options), n=1, cutoff=0.5)
    return f" (did you mean {close[0]!r}?)" if close else f" (one of {', '.join(sorted(options))})"


LAYER_KEYS = ("mask", "color", "roughness", "metallic", "height", "opacity", "alpha")


def _texgen():
    try:
        from . import texgen
    except ImportError:  # loaded by file path (tests, the worker)
        import importlib.util
        import os
        spec = importlib.util.spec_from_file_location("vb_texgen_for_materials",
                                                      os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                   "texgen.py"))
        texgen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(texgen)
    return texgen


def _layers(name, v):
    """'layers': [{'mask': expression, 'color', 'roughness', 'metallic' (0 or 1), 'height' (m), 'opacity'}] checked
    and normalised; None stays None."""
    if v is None:
        return None
    if isinstance(v, dict) or not isinstance(v, (list, tuple)):
        raise ValueError(f"preset {name}: layers must be a list of {{'mask': ..., 'color': ...}}")
    out = []
    for i, lay in enumerate(v):
        where = f"preset {name}: layers[{i}]"
        if not isinstance(lay, dict) or "mask" not in lay:
            raise ValueError(f"{where}: a dict with 'mask' (an expression) and what it changes")
        bad = [k for k in lay if k not in LAYER_KEYS]
        if bad:
            raise ValueError(f"{where}: unknown key {bad[0]!r}{_suggest(bad[0], LAYER_KEYS)}")
        err = _texgen().check_mask(lay["mask"])
        if err:
            raise ValueError(f"{where}: mask {lay['mask']!r}: {err}")
        if not any(k in lay for k in ("color", "roughness", "metallic", "height", "alpha")):
            raise ValueError(f"{where}: give what the layer changes: color, roughness, metallic, height or alpha")
        r = {"mask": lay["mask"].strip()}
        if lay.get("color") is not None:
            try:
                c = tuple(float(x) for x in lay["color"])
            except TypeError:
                c = ()
            if len(c) != 3 or min(c) < 0.0 or max(c) > 1.0:
                raise ValueError(f"{where}: color must be (r, g, b), linear 0..1")
            r["color"] = c
        for k in ("roughness", "opacity", "alpha"):
            if lay.get(k) is not None:
                r[k] = float(lay[k])
                if not 0.0 <= r[k] <= 1.0:
                    raise ValueError(f"{where}: {k} must be within 0..1")
        if lay.get("metallic") is not None:
            if float(lay["metallic"]) not in (0.0, 1.0):
                raise ValueError(f"{where}: metallic is 0 or 1 (metal or not)")
            r["metallic"] = float(lay["metallic"])
        if lay.get("height"):
            r["height"] = float(lay["height"])
            if abs(r["height"]) > 0.01:
                raise ValueError(f"{where}: height is metres of detail relief, within +-0.01")
        out.append(r)
    return out


def resolve(value):
    """A preset name or {'preset': name, key: override} -> the full parameter dict (with 'preset'). Raises
    ValueError for unknown presets or keys and for out-of-range values, with a suggestion."""
    if isinstance(value, str):
        name, over = value, {}
    elif isinstance(value, dict):
        over = dict(value)
        name = over.pop("preset", None)
        if name is None:
            raise ValueError(f"material {value!r}: 'preset' missing (one of {', '.join(sorted(PRESETS))})")
    else:
        raise ValueError(f"material {value!r}: a preset name or a dict with 'preset'")
    if name not in PRESETS:
        raise ValueError(f"unknown preset {name!r}{_suggest(name, PRESETS)}")
    out = dict(DEFAULT)
    out.update(PRESETS[name])
    for k, v in over.items():
        if k not in DEFAULT:
            raise ValueError(f"preset {name}: unknown key {k!r}{_suggest(k, DEFAULT)}")
        if k in COLOURS:
            try:
                v = tuple(float(c) for c in v)
            except TypeError:
                raise ValueError(f"preset {name}: {k} must be (r, g, b), linear 0..1") from None
            if len(v) != 3 or min(v) < 0.0 or max(v) > 1.0:
                raise ValueError(f"preset {name}: {k} must be (r, g, b), linear 0..1")
        elif k == "grain_axis":
            if v not in AXES:
                raise ValueError(f"preset {name}: grain_axis must be one of {', '.join(AXES)}")
        elif k == "alpha_mode":
            if v not in ALPHA_MODES:
                raise ValueError(f"preset {name}: alpha_mode {v!r}{_suggest(v, ALPHA_MODES)}")
        elif k == "seed":
            v = int(v)
        elif k == "layers":
            v = _layers(name, v)
        elif k == "grips":
            if v is not None:
                if not isinstance(v, (list, tuple)) or not all(
                        isinstance(x, str) or (isinstance(x, (list, tuple)) and len(x) == 3) for x in v):
                    raise ValueError(f"preset {name}: grips must be a list of empty names or (x, y, z) points")
                v = [x if isinstance(x, str) else tuple(float(c) for c in x) for x in v]
        elif k == "texture":
            if v is not None and (not isinstance(v, str) or not v.strip()):
                raise ValueError(f"preset {name}: texture must be a Poly Haven id or search words")
            v = v.strip() if v else None
        elif k in ("depth", "grain_spacing", "scale", "scratch_len", "emission_strength", "texture_scale",
                   "texture_depth", "grip_radius", "wear_width", "dirt_width", "weave_spacing", "pore_size"):  # lengths (m), factors
            v = float(v)
            if v < 0.0 or (v == 0.0 and k not in ("depth", "emission_strength", "texture_depth")):
                raise ValueError(f"preset {name}: {k} must be positive")
        else:
            v = float(v)
            if not 0.0 <= v <= 1.0:
                raise ValueError(f"preset {name}: {k} must be within 0..1")
        out[k] = v
    if "color" in over:  # the same material worn or scratched: its colours follow the new base colour
        base = PRESETS[name].get("color", DEFAULT["color"])
        ratio = [c / max(b, 1e-4) for c, b in zip(out["color"], base)]
        for layer in ("wear", "scratch"):
            ck = layer + "_color"
            if ck not in over and abs(out[layer + "_metallic"] - out["metallic"]) < 0.5:
                out[ck] = tuple(min(1.0, c * r) for c, r in zip(out[ck], ratio))
    out["preset"] = name
    return out


def alpha_mode(presets):
    """The (mode, cutoff) of a texture set from its resolved presets: one shared alpha_mode, the lowest cutoff.
    Raises ValueError naming the materials when the modes differ."""
    modes = {}
    for pr in presets:
        modes.setdefault(pr["alpha_mode"], []).append(str(pr.get("preset", "?")).capitalize())
    if len(modes) > 1:
        what = ", ".join(f"{m} ({'/'.join(dict.fromkeys(n))})" for m, n in modes.items())
        raise ValueError(f"mixed alpha modes in one texture set: {what}")
    if not modes:
        return "opaque", 0.5
    return next(iter(modes)), min(float(pr["alpha_cutoff"]) for pr in presets)
