"""Example game asset, bevelbake: a painted steel toolbox with pressed beads, a raised lid panel, a folding bail
handle with a rubber grip, two draw-latch clasps with rivets and a piano hinge.

Runs inside Blender with VibeBlend (vb in the namespace): scripts/beispiel_assets.py executes it and calls build().
Bevelbake: the hardware lows stay sharp, the bevel shader bakes rounded edges into the normal map (docs/bake.md).
Box and Lid are highlow: their highs carry the pressed beads and the raised panel (vb.stamp)."""
NAME = "Toolbox"
W, D, H, LID = 0.46, 0.22, 0.175, 0.05


def build():
    vb.clear()  # noqa: F821 (exec namespace)
    c = vb.collection(NAME)  # noqa: F821
    red = vb.mat("Paint", color=(0.45, 0.04, 0.03), metal=1.0, rough=0.45)  # noqa: F821
    steel = vb.mat("Steel", color=(0.55, 0.56, 0.58), metal=1.0, rough=0.35)  # noqa: F821
    rubber = vb.mat("Rubber", color=(0.02, 0.02, 0.02), rough=0.9)  # noqa: F821
    m, t = vb.mesh, vb.tube  # noqa: F821
    box = dict(dims=(W, D, H), loc=(0, 0, H / 2), bevel=0.006, mat=red, coll=c)
    lid = dict(dims=(W + 0.01, D + 0.01, LID), loc=(0, 0, H + LID / 2), bevel=0.008, mat=red, coll=c)
    m("cube", "Box", bevel_segments=2, **box)
    m("cube", "Lid", bevel_segments=2, **lid)
    vb.stamp(m("cube", "Box_high", bevel_segments=6, **box), "+Y -Y", "ribs", count=2, depth=-0.0025,  # noqa: F821
             width=0.014, margin=0.035)
    vb.stamp(m("cube", "Lid_high", bevel_segments=6, **lid), "+Z", "panel", depth=-0.002, margin=0.03)  # noqa: F821
    top = H + LID
    for side, x in (("L", -0.13), ("R", 0.13)):         # pivot ears of the bail handle
        m("cube", "Ear" + side, dims=(0.012, 0.03, 0.028), loc=(x + (0.009 if x < 0 else -0.009), 0, top + 0.012),
          mat=steel, coll=c)
    t([(-0.137, 0, top + 0.018), (-0.137, 0, top + 0.06), (0.137, 0, top + 0.06), (0.137, 0, top + 0.018)], 0.005,
      "Handle", fillet=0.016, mat=steel, coll=c)
    m("cylinder", "Grip", radius=0.012, depth=0.14, segments=24, rot=(0, 90, 0), loc=(0, 0, top + 0.06),
      bevel=0.004, mat=rubber, coll=c)
    for side, x in (("L", -0.16), ("R", 0.16)):         # draw latch: base plate, lever over the seam, two rivets
        parts = [m("cube", "Clasp" + side, dims=(0.04, 0.006, 0.03), loc=(x, -D / 2 - 0.003, H - 0.022),
                   mat=steel, coll=c),
                 m("cube", "Lever" + side, dims=(0.032, 0.007, 0.05), loc=(x, -D / 2 - 0.0085, H + 0.005),
                   mat=steel, coll=c),
                 vb.rivets([(x - 0.013, -D / 2 - 0.006, H - 0.03), (x + 0.013, -D / 2 - 0.006, H - 0.03)],  # noqa: F821
                           0.003, "-Y", name="Rivet" + side, mat=steel, coll=c)]
        vb.join(parts, "Clasp" + side)  # noqa: F821
    t([(-W / 2 + 0.02, D / 2 + 0.004, H), (W / 2 - 0.02, D / 2 + 0.004, H)], 0.004, "Hinge", mat=steel, coll=c)
    vb.asset("#" + NAME, res=1024, workflow="bevelbake",  # noqa: F821
             # small hardware with domes: real chamfers (a baked bevel jumps at the rivets' UV seams)
             part_workflows={"Box": "highlow", "Lid": "highlow", "ClaspL": "midpoly", "ClaspR": "midpoly"},
             collision="auto", lods=2,
             # the steel hardware is handled most: its edges polish brighter than the preset's (look.edges)
             materials={"Paint": {"preset": "painted_metal", "color": (0.45, 0.04, 0.03)},
                        "Steel": {"preset": "steel", "wear": 0.7}, "Rubber": "rubber"})
