"""Example game asset, midpoly (the default way): a steel ammo can with pressed side panels, a lid with a rubber
gasket, a fold-down carrying handle, a cam latch and an end hinge.

Runs inside Blender with VibeBlend (vb in the namespace): scripts/beispiel_assets.py executes it and calls build().
Midpoly: the hardware lows carry real bevels and weighted normals, the bake adds AO and the material layers.
The pressed panels come from Body_high and Lid_high (vb.stamp, highlow for those two parts)."""
NAME = "AmmoBox"
W, D, H, LID = 0.30, 0.15, 0.155, 0.035


def build():
    vb.clear()  # noqa: F821 (exec namespace)
    c = vb.collection(NAME)  # noqa: F821
    olive = vb.mat("Olive", color=(0.17, 0.19, 0.09), metal=1.0, rough=0.5)  # noqa: F821
    steel = vb.mat("Steel", color=(0.55, 0.56, 0.58), metal=1.0, rough=0.35)  # noqa: F821
    rubber = vb.mat("Rubber", color=(0.02, 0.02, 0.02), rough=0.9)  # noqa: F821
    m, t = vb.mesh, vb.tube  # noqa: F821
    body = dict(dims=(W, D, H), loc=(0, 0, H / 2), bevel=0.008, mat=olive, coll=c)
    lid = dict(dims=(W + 0.008, D + 0.008, LID), loc=(0, 0, H + 0.004 + LID / 2), bevel=0.006, mat=olive, coll=c)
    m("cube", "Body", bevel_segments=2, **body)
    vb.stamp(m("cube", "Body_high", bevel_segments=6, **body), "+Y -Y", "panel", depth=0.004,  # noqa: F821
             margin=0.025)
    vb.stamp("Body_high", "+X -X", "panel", depth=0.003, margin=0.022)  # noqa: F821
    m("cube", "Lid", bevel_segments=2, **lid)
    vb.stamp(m("cube", "Lid_high", bevel_segments=6, **lid), "+Z", "ribs", count=2, depth=-0.003,  # noqa: F821
             width=0.016, margin=0.03)
    gasket = [(x * (W / 2 - 0.004), y * (D / 2 - 0.004), H + 0.002) for x, y in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
    t(gasket, 0.003, "Gasket", closed=True, fillet=0.008, mat=rubber, coll=c)
    top = H + 0.004 + LID
    for side, x in (("L", -0.07), ("R", 0.07)):          # handle clips riveted to the lid
        m("cube", "Clip" + side, dims=(0.02, 0.016, 0.008), loc=(x, 0, top + 0.004), mat=olive, coll=c)
    t([(-0.07, 0.0, top + 0.006), (-0.07, -0.045, top + 0.006), (0.07, -0.045, top + 0.006), (0.07, 0.0, top + 0.006)],
      0.0045, "Handle", fillet=0.012, mat=steel, coll=c)
    latch = [m("cube", "Latch", dims=(0.012, 0.06, 0.07), loc=(W / 2 + 0.006, 0, H - 0.01), mat=olive, coll=c),
             vb.rivets([(W / 2 + 0.012, 0, H - 0.035)], 0.005, "+X", name="Pivot", mat=steel, coll=c)]  # noqa: F821
    vb.join(latch, "Latch")  # noqa: F821
    t([(-W / 2 - 0.006, -0.05, H + 0.004), (-W / 2 - 0.006, 0.05, H + 0.004)], 0.006, "Knuckle", mat=olive,
      coll=c)
    hinge = vb.add("empty", "Hinge", loc=(-W / 2 - 0.006, 0, H + 0.004), coll=c)  # noqa: F821
    vb.parent(["Handle", "ClipL", "ClipR", "Gasket", hinge], "Lid")  # noqa: F821
    vb.asset("#" + NAME, res=1024, part_workflows={"Body": "highlow", "Lid": "highlow"},  # noqa: F821
             rigid_groups={"body": ["Body", "Latch", "Knuckle"], "lid": ["Lid", "Gasket", "Handle", "ClipL", "ClipR"]},
             merge={f"SM_{NAME}_Body": ["Body", "Latch", "Knuckle"],
                    f"SM_{NAME}_Lid": ["Lid", "Gasket", "Handle", "ClipL", "ClipR"]},
             pivots={f"SM_{NAME}_Lid": "Hinge"}, collision="box", lods="auto",
             materials={"Olive": {"preset": "painted_metal", "color": (0.17, 0.19, 0.09)}, "Steel": "steel",
                        "Rubber": "rubber"})
