"""Example game asset, highlow: a pressed-steel jerry can (20 l) with X-stamped sides, a weld seam around the rim, the
classic triple handle and a spout with a knurled cap.

Runs inside Blender with VibeBlend (vb in the namespace): scripts/beispiel_assets.py executes it and calls build().
Highlow: the low Body is a rounded box; Body_high carries the stamped sides (vb.stamp), Body_high_seam is the weld
bead (a floater). Cap_high has the knurling (vb.knurl). Both bake into normal maps; Handle and Spout stay midpoly."""
NAME = "GasCanister"
W, D, H = 0.345, 0.165, 0.47          # a real 20 l can, 14 mm pressed corners


def build():
    vb.clear()  # noqa: F821 (exec namespace)
    c = vb.collection(NAME)  # noqa: F821
    paint = vb.mat("Paint", color=(0.16, 0.19, 0.10), metal=1.0, rough=0.5)  # noqa: F821
    cap = vb.mat("Cap", color=(0.05, 0.05, 0.05), metal=1.0, rough=0.5)  # noqa: F821
    m, box = vb.mesh, dict(dims=(W, D, H), loc=(0, 0, H / 2), bevel=0.014, mat=paint, coll=c)  # noqa: F821
    m("cube", "Body", bevel_segments=3, **box)
    vb.stamp(m("cube", "Body_high", bevel_segments=6, **box), "+Y -Y", "x", depth=0.005, margin=0.038,  # noqa: F821
             width=0.034, soft=0.010)
    rim = [(x * (W / 2 + 0.001), 0, H / 2 + z * (H / 2 + 0.001)) for x, z in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
    vb.tube(rim, 0.0028, "Body_high_seam", closed=True, mat=paint, coll=c)  # noqa: F821
    hz = H + 0.048                     # triple handle: a bar on four posts
    parts = [vb.tube([(-0.155, 0, hz), (0.045, 0, hz)], 0.013, "Handle", mat=paint, coll=c)]  # noqa: F821
    parts += [vb.tube([(x, 0, H - 0.004), (x, 0, hz)], 0.0095, f"Post{i}", mat=paint, coll=c)  # noqa: F821
              for i, x in enumerate((-0.145, -0.08, -0.015, 0.035))]
    vb.join(parts, "Handle")  # noqa: F821
    m("cylinder", "Spout", radius=0.021, depth=0.03, segments=32, loc=(0.115, 0, H + 0.013), mat=paint, coll=c)
    cp = dict(radius=0.027, depth=0.032, loc=(0.115, 0, H + 0.044), mat=cap, coll=c)
    m("cylinder", "Cap", segments=32, bevel=0.003, bevel_segments=2, **cp)
    vb.knurl(m("cylinder", "Cap_high", segments=144, bevel=0.003, bevel_segments=4, **cp), ribs=36)  # noqa: F821
    vb.asset("#" + NAME, res=1024, part_workflows={"Body": "highlow", "Cap": "highlow"},  # noqa: F821
             collision="convex", lods="auto",
             materials={"Paint": {"preset": "painted_metal", "color": (0.16, 0.19, 0.10)},
                        "Cap": {"preset": "painted_metal", "color": (0.03, 0.03, 0.03)}})
