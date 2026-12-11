"""Example game asset, midpoly: a 16 oz claw hammer (330 mm), built without a reference model from real measures.

Runs inside Blender with VibeBlend (vb in the namespace): scripts/beispiel_assets.py executes it and calls build().
Every form is a vb.loft (a cross-section that changes along a path): the hickory handle swells at the butt, thins
in the middle and flares into the eye; the forged head runs from a crowned round face over a slim neck into the
cheeks of the eye block; the claw is two curved prongs that part into a V. The striking face is bare steel, the rest
of the head black paint that wears off at the edges."""
NAME = "Hammer"
ZH = 0.31                              # head axis height (the handle stands on its butt at z = 0)


def build():
    vb.clear()  # noqa: F821 (exec namespace)
    c = vb.collection(NAME)  # noqa: F821
    wood = vb.mat("Wood", color=(0.45, 0.30, 0.16), rough=0.6)  # noqa: F821
    paint = vb.mat("Paint", color=(0.02, 0.022, 0.025), metal=0.0, rough=0.5)  # noqa: F821
    steel = vb.mat("Steel", color=(0.6, 0.6, 0.6), metal=1.0, rough=0.3)  # noqa: F821
    L = vb.loft  # noqa: F821
    # handle: oval, long axis in the swing plane (X); butt swell, slim waist, flare into the eye
    L([(0, 0, z) for z in (0.0, 0.03, 0.09, 0.17, 0.25, 0.288, 0.326)],
      [(0.034, 0.027), (0.036, 0.028), (0.031, 0.023), (0.026, 0.019), (0.027, 0.020), (0.032, 0.023),
       (0.027, 0.019)], "Handle", shape=2.4, side="X", bevel=0.005, mat=wood, coll=c)
    # head along -X: collar behind the face, bell, slim neck, cheeks of the eye block (Y wide, Z tall); sharp ends
    # (bevel=0) that hardsurface chamfers: the end spans are longer than the chamfer
    x = (-0.072, -0.058, -0.050, -0.038, -0.024, -0.015, 0.02)
    head = [L([(xx, 0, ZH) for xx in x], [0.0305, 0.0305, 0.024, 0.0205, (0.023, 0.03), (0.026, 0.04), (0.026, 0.04)],
              "Head", shape=[2, 2, 2, 2.6, 3.2, 4, 4], side="Y", bevel=0, mat=paint, coll=c)]
    # bare steel striking face: a crown on the collar's flat end, reaching 4 mm into the head so that its back
    # rounding is hidden
    head.append(L([(xx, 0, ZH) for xx in (-0.0745, -0.0738, -0.0728, -0.0717, -0.068)],
                  [0.012, 0.019, 0.0215, 0.0222, 0.0222], "Face", side="Y", bevel=0.0005, mat=steel, coll=c))
    # claw: two prongs from inside the eye block, curving down and parting into a V
    for i, s in enumerate((-1, 1)):
        pts = [(0.005, s * 0.0062, ZH + 0.002), (0.028, s * 0.0064, ZH + 0.001), (0.046, s * 0.0068, ZH - 0.008),
               (0.058, s * 0.0074, ZH - 0.022), (0.063, s * 0.0078, ZH - 0.034)]
        head.append(L(pts, [(0.0124, 0.036), (0.0122, 0.024), (0.0118, 0.016), (0.011, 0.0095), (0.0095, 0.004)],
                      f"Claw{i}", shape=3, side="Y", bevel=0.001, mat=paint, coll=c))
    vb.join(head, "Head")  # noqa: F821
    vb.asset("#" + NAME, res=1024, collision="convex", lods="auto",  # noqa: F821
             materials={"Wood": {"preset": "wood", "color": (0.45, 0.30, 0.16), "grain_axis": "z"},
                        "Paint": {"preset": "painted_metal", "color": (0.02, 0.022, 0.025), "wear": 0.45,
                                  "wear_width": 0.003},
                        "Steel": {"preset": "steel", "roughness": 0.3}})
