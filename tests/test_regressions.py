"""Regression tests for issues found while dogfooding (one headless Blender for the module)."""
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402

from tests._blender import PKG, BlenderCase  # noqa: E402
from tests.test_e2e import free_port  # noqa: E402


class Regressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = start_headless(port=cls.port, wait=180)
        cls.c = Client(port=cls.port)
        cls.c.connect(timeout=10)
        cls.version = tuple(int(x) for x in re.search(r"Blender (\d+)\.(\d+)", cls.c.call("ping")["text"]).groups())

    @classmethod
    def tearDownClass(cls):
        try:
            cls.c.call("quit")
        except Exception:
            pass
        cls.c.close()
        try:
            cls.proc.wait(timeout=20)
        except Exception:
            cls.proc.kill()

    def setUp(self):
        self.c.call("exec", code="vb.clear()", diff=False)

    def ex(self, code):
        r = self.c.call("exec", code=code, diff=False)
        self.assertTrue(r["ok"], r["text"])
        return r["text"]

    def val(self, expr):
        import ast
        t = self.ex(expr).strip()
        self.assertTrue(t.startswith("=> "), t)
        return ast.literal_eval(t[3:])

    def test_dsl_type_alias_refers_to_existing_node(self):
        self.ex("vb.shader('A', 'n = TexNoise\\nn.Fac > bsdf.Roughness\\nprincipled; Metallic=1')")
        links = self.val("[(l.from_node.name, l.to_socket.name) for l in D.materials['A'].node_tree.links if l.from_node.name=='n']")
        self.assertEqual(links, [("n", "Roughness")])
        self.assertEqual(self.val("D.materials['A'].node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value"), 1.0)
        # creating a node literally named like an alias still creates a new node
        self.ex("vb.shader('A', 'ramp = ValToRGB')")
        self.assertEqual(self.val("D.materials['A'].node_tree.nodes['ramp'].bl_idname"), "ShaderNodeValToRGB")

    def test_dsl_key_equals_socket_links(self):
        self.ex("o = vb.mesh('plane','G')\nvb.gn(o, 'in Count: Int = 7\\npts = MeshLine; Count=in.Count\\npts > out.Geometry')")
        self.assertEqual(self.val("[(l.from_socket.name, l.to_socket.name) for l in D.node_groups['G_GN'].links if l.to_node.name=='pts']"),
                         [("Count", "Count")])
        self.ex("vb.gn_set('G', Count=9)")
        self.assertEqual(self.val("len(D.objects['G'].evaluated_get(C.evaluated_depsgraph_get()).data.vertices)"), 9)

    def test_render_overrides_are_temporary(self):
        self.ex("vb.mesh('cube'); vb.studio(); C.scene.render.resolution_x=1920; C.scene.render.resolution_y=1080")
        eng = self.val("C.scene.render.engine")
        self.ex("vb.render(res=(64,36), engine='CYCLES', samples=1)")
        self.assertEqual(self.val("(C.scene.render.resolution_x, C.scene.render.resolution_y, C.scene.render.engine)"), (1920, 1080, eng))

    def test_inspect_reports_gn_instances(self):
        self.ex("o = vb.mesh('plane','P')\nvb.gn(o, 'c = MeshCube\\ni = InstanceOnPoints\\nin.Geometry > i.Points\\nc.Mesh > i.Instance\\njoin = JoinGeometry\\nin.Geometry > join.Geometry\\ni.Instances > join.Geometry\\njoin > out.Geometry')")
        t = self.c.call("inspect", target="P")["text"]
        self.assertRegex(t, r"evaluated v\d+ f\d+ instances4")

    def test_bevel_shows_width_not_aliased_pct(self):
        self.ex("vb.mod(vb.mesh('cube','B'), 'BEVEL', width=.05)")
        t = self.c.call("inspect", target="B")["text"]
        self.assertIn("width=0.05", t)
        self.assertNotIn("width_pct", t)

    def test_view_leaves_no_temp_data(self):
        before = self.val("(len(D.worlds), len(D.materials), len(D.lights), len(D.objects), len(D.cameras))")
        for sh in ("solid", "material"):
            r = self.c.call("view", view="persp", size=128, shading=sh)
            self.assertTrue(r["ok"], r["text"])
        self.assertEqual(self.val("(len(D.worlds), len(D.materials), len(D.lights), len(D.objects), len(D.cameras))"), before)

    def test_operator_traceback_is_squashed(self):
        code = """
class OBJECT_OT_vb_boom(bpy.types.Operator):
    bl_idname = 'object.vb_boom'
    bl_label = 'boom'
    def execute(self, context):
        import vb_missing_module_xyz
        return {'FINISHED'}
if hasattr(bpy.types, 'OBJECT_OT_vb_boom'):
    bpy.utils.unregister_class(bpy.types.OBJECT_OT_vb_boom)
bpy.utils.register_class(OBJECT_OT_vb_boom)
bpy.ops.object.vb_boom()
"""
        r = self.c.call("exec", code=code, diff=False)
        self.assertFalse(r["ok"])
        t = r["text"]
        self.assertIn("No module named 'vb_missing_module_xyz'", t)
        self.assertNotIn("Traceback (most recent call last)", t)
        self.assertIn("hint:", t)
        self.assertLess(len(t), 900, t)

    def test_traceback_squash_is_linear_time(self):
        import time
        sys.path.insert(0, os.path.join(ROOT, "src", "vibeblend", "blender_addon"))
        import importlib.util
        spec = importlib.util.spec_from_file_location("_ex", os.path.join(ROOT, "src", "vibeblend", "blender_addon", "executor.py"))
        src = open(spec.origin, encoding="utf-8").read()
        rx = re.compile(re.search(r'_RX_TB = re.compile\((r".*?"), re.M\)', src).group(1)[2:-1], re.M)
        bad = 'Traceback (most recent call last):\n  File "/x.py", line 1, in f\n    ' + "a " * 40 + "\nnot an exception line\n"
        t = time.perf_counter()
        self.assertIsNone(rx.search(bad))
        self.assertLess(time.perf_counter() - t, 0.5)   # the old pattern backtracked exponentially here

    def test_scene_doctor(self):
        self.ex("fl = vb.mesh('plane','Floor',size=10)\n"
                "vb.mesh('cube','Crate', loc=(0,0,1)); vb.mesh('cube','Top', size=1, loc=(0,0,2.5))\n"
                "vb.mesh('uvsphere','Ball', radius=.5, loc=(3,0,1.2)); vb.mesh('cube','Sunk', loc=(-3,0,.6))\n"
                "vb.mesh('uvsphere','Clash', radius=.6, loc=(0.9,0,1))\n"
                "f = vb.mesh('cube','Flat', loc=(3,3,1)); f.scale=(2,1,1); vb.mod(f,'BEVEL',width=.1)\n"
                "g = vb.mesh('cube','Mirror', loc=(-3,3,1)); g.scale.x = -1\n"
                "vb.mesh('cube','Inner', size=.5, loc=(0,0,1))")
        t = self.c.call("inspect", target="check")["text"]
        for frag in ("Ball floats 0.7m above Floor", "Sunk sinks 0.4m into Floor", "Crate intersects Clash",
                     "Inner is inside Crate", "Flat has non-uniform scale with BEVEL", "Mirror has negative scale",
                     "no scene camera"):
            self.assertIn(frag, t)
        self.assertNotIn("Top floats", t)                 # resting on Crate
        self.assertNotIn("Crate intersects Top", t)       # touching, not intersecting
        self.assertIn("1 issue", self.ex("print(vb.check('Ball'))"))

    def test_scene_doctor_rooms_bowls_groups(self):
        t = self.ex("vb.clear(); vb.mesh('plane','Floor',size=10); vb.mesh('plane','Ceiling',size=10,loc=(0,0,3))\n"
                    "vb.mesh('cube','Lamp',size=.3,loc=(2,2,2.85)); vb.mesh('cube','Box',size=1,loc=(0,0,.5))\n"
                    "w = vb.mesh('cube','Wall',loc=(0,4.9,1.5)); w.scale=(5,.1,1.5)\n"
                    "p = vb.mesh('cube','Picture',size=.5,loc=(0,4.775,1.8)); p.scale.y=.1\n"
                    "vb.mesh('cylinder','Bowl',radius=.5,depth=.4,fill=False,loc=(-2,-2,.2))\n"   # open tube, no bottom:
                    "vb.mesh('uvsphere','Apple',radius=.1,loc=(-2,-2,.1))\n"                       # the apple sits on the floor
                    "b = vb.mesh('cube','CarBody',loc=(3,-3,1.5)); b.scale=(1,.5,.25)\n"
                    "vb.mesh('cylinder','CarWheel',radius=.3,depth=.1,loc=(3.6,-3.55,1.2),rot=(90,0,0))\n"
                    "vb.mesh('cube','TableTop',loc=(-3,2,.8)); vb.obj('TableTop').scale=(.6,.4,.03)\n"
                    "vb.mesh('cylinder','TableLeg',radius=.03,depth=.79,loc=(-3,2,.395))\n"
                    "vb.camera((0,-4,-2),(0,0,0))\n"
                    "print(vb.check())")
        self.assertIn("CarBody, CarWheel (touching each other) float 0.9m above Floor", t)
        self.assertIn("vb.ground(['CarBody', 'CarWheel'], z=0, group=True)", t)
        self.assertIn("camera is 2m below the ground", t)
        self.assertIn("note: 1 small overlap between parts of the same model", t)
        for bad in ("Ceiling", "Lamp", "Box", "Picture", "Apple", "TableLeg intersects"):
            self.assertNotIn(bad + " ", t.split("\n", 1)[1])   # no false alarms (header lists the grounds)
        t = self.ex("vb.parent('CarWheel','CarBody'); print(vb.check('Car*'))")
        fix = re.search(r"-> (vb\.ground\(.*\))", t).group(1)
        self.assertEqual(fix, "vb.ground(['CarBody'], z=0, group=True)")   # the root; the child follows
        self.assertIn("no issues", self.ex(fix + "; print(vb.check('Car*'))"))  # lowest part (the wheel) lands

    def test_scene_doctor_review_cases(self):
        # default collection is no model boundary; things parented to the floor stay separate objects
        t = self.ex("vb.clear(); fl = vb.mesh('plane','Floor',size=20)\n"
                    "vb.mesh('cube','Sofa',loc=(0,0,1)); vb.mesh('cube','Lamp',size=1,loc=(1.3,0,.5))\n"
                    "vb.mesh('cube','Crate',loc=(5,0,1)); vb.mesh('cube','Clash',loc=(6,0,1))\n"
                    "vb.parent('Crate', fl); vb.parent('Clash', fl)\n"
                    "print(vb.check())")
        self.assertRegex(t, r"(Sofa intersects Lamp|Lamp intersects Sofa)")
        self.assertRegex(t, r"(Crate intersects Clash|Clash intersects Crate)")
        self.assertNotIn("joint", t)
        # a terrain referenced by a GN Object Info node is still the ground
        t = self.ex("vb.clear(); ter = vb.mesh('grid','Terrain',size=20,segments=10)\n"
                    "vb.mesh('cube','Kite',size=1,loc=(0,0,3))\n"
                    "ng = bpy.data.node_groups.new('Scatter','GeometryNodeTree')\n"
                    "ng.nodes.new('GeometryNodeObjectInfo').inputs[0].default_value = ter\n"
                    "print(vb.check())")
        self.assertIn("Kite floats 2.5m above Terrain", t)
        # moving an Empty parent checks its children
        self.ex("e = bpy.data.objects.new('Rig', None); bpy.context.scene.collection.objects.link(e)\n"
                "vb.ground('Kite'); vb.parent('Kite', e)")
        r = self.c.call("exec", code="vb.obj('Rig').location.z += 2")["text"]
        self.assertIn("check: Kite floats 2m above Terrain", r)
        self.assertIn("vb.ground('Rig', z=0)", r)

    def test_light_estimate(self):
        base = "vb.clear(); h = vb.mesh('monkey','Hero'); vb.ground(h); vb.camera((6,-6,4),(0,0,1))\n"
        t = self.ex(base + "vb.studio(h, cam=False); print(vb.check())")
        self.assertIn("no issues", t)
        self.assertRegex(t, r"note: light at the subject ~\d")
        t = self.ex(base + "vb.light('SUN', 1000, rot=(40,0,30)); print(vb.check())")
        self.assertIn("overexposed -> lower light energy ~x333", t)
        t = self.ex(base + "vb.light('POINT', 10, loc=(10,0,5)); print(vb.check())")
        self.assertIn("renders will be dark -> raise light energy", t)
        t = self.ex(base + "vb.light('SPOT', 1000, loc=(0,-5,3), rot=(0,0,0), name='Spot'); vb.mesh('cube','Box',loc=(4,0,1))\n"
                    "vb.light('POINT', 1000, loc=(4,0,1), name='Bulb'); vb.light('SUN', 3, rot=(40,0,30)); print(vb.check())")
        self.assertIn("spot Spot misses the subject", t)
        self.assertIn("light Bulb is inside Box", t)
        t = self.ex(base + "vb.world(sky=True); print(round(bpy.context.scene.world.node_tree.nodes['Background']"
                    ".inputs['Strength'].default_value, 2)); print(vb.check())")
        self.assertIn("0.25", t)                       # Blender's physical sky at strength 1 overexposes
        self.assertIn("no issues", t)

    def test_exec_auto_check_and_duplicates(self):
        self.ex("vb.clear(); vb.mesh('plane','Floor',size=10); vb.mesh('cube','Crate',loc=(0,0,1))")
        r = self.c.call("exec", code="vb.mesh('uvsphere','Ball',radius=.5,loc=(3,0,1.2))")["text"]
        self.assertIn("check: Ball floats 0.7m above Floor (ok if flying or supports come next)", r)
        r = self.c.call("exec", code="vb.ground('Ball')")["text"]
        self.assertNotIn("check:", r)                     # fixed -> silent
        r = self.c.call("exec", code="vb.obj('Crate').name = 'Box'")["text"]
        self.assertNotIn("check:", r)                     # renames are not moves
        self.ex("vb.dup('Box')")
        t = self.ex("print(vb.check())")
        self.assertIn("Box.001 is an exact duplicate of Box at the same spot (z-fighting) -> vb.delete('Box.001')", t)

    def test_material_checks_and_uv(self):
        self.ex("vb.clear(); vb.mesh('plane','Floor',size=10); vb.studio(); vb.frame_camera()")
        r = self.c.call("exec", code=(
            "me = bpy.data.meshes.new('Box'); me.from_pydata([(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)],"
            " [], [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)])\n"
            "b = bpy.data.objects.new('Box', me); bpy.context.scene.collection.objects.link(b)\n"
            "m = vb.mat('Wood'); nt = m.node_tree; bs = nt.nodes['Principled BSDF']\n"
            "t = nt.nodes.new('ShaderNodeTexImage'); img = bpy.data.images.new('wood.png', 8, 8)\n"
            "img.source = 'FILE'; img.filepath = '/nonexistent/wood.png'; t.image = img\n"
            "nt.links.new(t.outputs[0], bs.inputs['Base Color']); vb.assign(b, m)"))["text"]
        self.assertIn("check: material Wood: image 'wood.png' not found at /nonexistent/wood.png (renders magenta)", r)
        self.assertIn("Box has no UV map but material Wood maps image 'wood.png' by UV (renders one flat colour) -> vb.uv(['Box'])", r)
        r = self.c.call("exec", code="bpy.data.images['wood.png'].source = 'GENERATED'; vb.uv('Box', size=.5)\n"
                                     "print(round(max(l.uv[0] for l in vb.obj('Box').data.uv_layers[0].data), 3))")["text"]
        self.assertIn("2.0", r)                           # world-scale: 1 m edge = 2 UV units at size=.5
        self.assertNotIn("check:", r)
        r = self.c.call("exec", code=(
            "nt = bpy.data.materials['Wood'].node_tree; bs = nt.nodes['Principled BSDF']\n"
            "r = nt.nodes.new('ShaderNodeTexImage'); r.image = bpy.data.images.new('rough', 8, 8); nt.links.new(r.outputs[0], bs.inputs['Roughness'])\n"
            "n = nt.nodes.new('ShaderNodeTexImage'); n.image = bpy.data.images.new('nrm', 8, 8); nt.links.new(n.outputs[0], bs.inputs['Normal'])"))["text"]
        self.assertIn("image 'rough' is sRGB but drives Roughness", r)          # auto check after a node edit
        self.assertIn("image 'nrm' feeds Principled BSDF's Normal directly", r)
        t = self.ex("bpy.data.images['rough'].colorspace_settings.name = 'Non-Color'\n"
                    "nt = bpy.data.materials['Wood'].node_tree; n = nt.nodes['Image Texture.002']\n"
                    "nm = nt.nodes.new('ShaderNodeNormalMap'); nt.links.new(n.outputs[0], nm.inputs['Color'])\n"
                    "nt.links.new(nm.outputs[0], nt.nodes['Principled BSDF'].inputs['Normal'])\n"
                    "m = vb.mat('Dark'); m.node_tree.links.remove(m.node_tree.nodes['Material Output'].inputs['Surface'].links[0])\n"
                    "vb.assign('Floor', m); nt.nodes.new('ShaderNodeTexImage')\n"   # unconnected leftover: not rendered
                    "print(vb.check())")
        self.assertIn("image 'nrm' is sRGB but drives the normal map", t)
        self.assertNotIn("has no image", t)
        self.assertIn("material Dark: nothing is connected to the Material Output's Surface (renders black)", t)
        self.assertNotIn("rough", t)
        self.assertNotIn("Box has no UV", t)

    def test_mesh_orientation_boolean_cutter_and_apply(self):
        self.ex("vb.clear(); vb.mesh('plane','Floor',size=20); vb.studio(); vb.frame_camera()")
        r = self.c.call("exec", code=(
            "V = [(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)]\n"
            "F = [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]\n"
            "def mk(name, faces, x):\n"
            "    me = bpy.data.meshes.new(name); me.from_pydata(V, [], faces)\n"
            "    o = bpy.data.objects.new(name, me); bpy.context.scene.collection.objects.link(o); o.location.x = x\n"
            "mk('Good', F, 0); mk('Inv', [f[::-1] for f in F], 2); mk('Mixed', F[:3] + [f[::-1] for f in F[3:]], 4)"))["text"]
        self.assertIn("Inv is inside out (normals point inward", r)        # automatic check on new objects
        self.assertIn("Mixed has flipped faces (inconsistent normals", r)
        self.assertNotIn("Good", r.split("check:", 1)[-1])
        t = self.ex("n = vb.mesh('cube','Neg',loc=(7,0,1)); n.scale = (-1,1,1); vb.apply(n, 'transforms')\n"
                    "w = vb.mesh('cube','Wall',size=2,loc=(0,5,1)); cut = vb.mesh('plane','Cutter',size=1,loc=(0,5,1))\n"
                    "cut.hide_render = True; vb.mod(w, 'BOOLEAN', object=cut); vb.fix_normals(['Inv','Mixed'])\n"
                    "print(vb.check())")
        self.assertNotIn("Neg", t)                          # applying a negative scale keeps the normals outward
        self.assertNotIn("Inv", t)
        self.assertNotIn("Mixed", t)
        self.assertIn("Wall: BOOLEAN cutter Cutter is open (holes): the result will be wrong", t)
        t = self.ex("vb.mod('Cutter', 'SOLIDIFY', thickness=.2); print(vb.check())")   # evaluated cutter is closed
        self.assertNotIn("Cutter", t)
        t = self.ex("import bmesh\nroom = vb.mesh('cube', 'Room', size=60, loc=(0, 0, 0))\n"   # inward on purpose
                    "with vb.bm(room) as b: bmesh.ops.reverse_faces(b, faces=b.faces)\nprint(vb.check())")
        self.assertNotIn("Room is inside out", t)
        t = self.ex("o = vb.mesh('uvsphere', 'Smooth'); o.scale = (-1, 1, 1)\n"
                    "o.data.normals_split_custom_set_from_vertices([v.co.normalized() for v in o.data.vertices])\n"
                    "vb.apply(o, 'transforms')\n"
                    "ns = [c.vector for c in o.data.corner_normals] if hasattr(o.data, 'corner_normals') else None\n"
                    "if ns is None:\n    o.data.calc_normals_split(); ns = [l.normal for l in o.data.loops]\n"
                    "print('maxerr', round(max((ns[i] - o.data.vertices[l.vertex_index].co.normalized()).length"
                    " for i, l in enumerate(o.data.loops)), 3))")
        self.assertIn("maxerr 0.0", t)                      # custom normals follow the mirrored mesh

    def test_animation_range_check(self):
        self.ex("vb.clear(); vb.mesh('plane','Floor',size=10); b = vb.mesh('cube','Box',loc=(0,0,1)); vb.studio(); vb.frame_camera()\n"
                "s = bpy.context.scene; s.frame_start, s.frame_end = 1, 250\n"
                "vb.animate(b, 'location', {1: (0,0,1), 60: (2,0,1)})")
        t = self.ex("print(vb.check())")
        self.assertIn("note: animation ends at frame 60, the scene at 250 (190 still frames) -> scene.frame_end = 60", t)
        t = self.ex("bpy.context.scene.frame_end = 40; print(vb.check())")
        self.assertIn("animation runs to frame 60 but the scene ends at 40 (cut off in renders) -> scene.frame_end = 60", t)
        t = self.ex("bpy.context.scene.frame_end = 60; print(vb.check())")
        self.assertNotIn("animation", t)

    def test_studio_reuses_ground_and_ignores_it_as_subject(self):
        t = self.ex("vb.clear(); vb.mesh('plane','Floor',size=10); vb.mesh('cube','Box',loc=(0,0,1))\n"
                    "r = vb.studio(); r = vb.studio()\n"
                    "print(sorted(o.name for o in bpy.context.scene.objects if o.type == 'MESH'), r['floor'].name,"
                    " round(r['key'].location.x, 1))")
        self.assertIn("['Box', 'Floor'] Floor 4.3", t)     # no coplanar Floor.001; lights sized for the box, not the floor

    def test_frame_camera_creates_missing_camera(self):
        t = self.ex("vb.clear(); vb.mesh('plane','Floor',size=10); vb.mesh('cube','Crate',loc=(0,0,1))\n"
                    "c = vb.frame_camera(); print(c.name, bpy.context.scene.camera.name); print(vb.frame())")
        self.assertIn("Camera Camera", t)
        self.assertIn("Crate", t)
        t = self.c.call("exec", code="[vb.mesh('cube', 'C%d' % i, loc=(3 * i, 5, 1)) for i in range(70)]\n"
                    "m = vb.mat('Lost'); im = bpy.data.images.new('lost.png', 4, 4); im.source = 'FILE'; im.filepath = '/nonexistent/lost.png'\n"
                    "t = m.node_tree.nodes.new('ShaderNodeTexImage'); t.image = im\n"
                    "m.node_tree.links.new(t.outputs[0], m.node_tree.nodes['Principled BSDF'].inputs['Base Color'])\n"
                    "vb.assign(vb.ls('C*', 'MESH'), m)")["text"]
        self.assertIn("check: material Lost: image 'lost.png' not found", t)  # 70 new objects: materials still checked

    def test_scene_doctor_terrain(self):
        t = self.ex("vb.clear(); import math\n"
                    "ter = vb.mesh('grid','Terrain',size=20,segments=40)\n"
                    "for v in ter.data.vertices: v.co.z = 1.5*math.sin(v.co.x*.3)*math.cos(v.co.y*.3)\n"
                    "ter.data.update()\n"
                    "vb.mesh('cone','Tree',radius=.5,depth=2,loc=(2,3,5)); vb.ground('Tree', on='Terrain')\n"
                    "vb.mesh('cube','Kite',size=1,loc=(-5.236,0,1)); vb.mesh('cube','Rock',size=1,loc=(5.236,0,1.5))\n"
                    "src = vb.mesh('cone','Pine',radius=.3,depth=1,loc=(0,0,-20))\n"
                    "pines = vb.scatter(src, 'Terrain', count=30, seed=3); vb.delete(src)\n"
                    "print(vb.check())")
        self.assertIn("Kite floats 2m above Terrain", t)
        self.assertIn("vb.ground('Kite', on='Terrain')", t)
        self.assertRegex(t, r"Rock sinks 0\.4\d+m into Terrain")
        self.assertNotIn("Tree", t)
        self.assertNotRegex(t, r"Pine[.\d]* (floats|sinks)")  # scatter puts bottoms (not origins) on the surface
        self.assertIn("ground: Terrain", t)
        t = self.ex("vb.mesh('icosphere','Stone',radius=.2,loc=(0,0,-9))\n"   # GN instance template parked below
                    "ng = bpy.data.node_groups.new('Inst','GeometryNodeTree')\n"
                    "ng.nodes.new('GeometryNodeObjectInfo').inputs[0].default_value = vb.obj('Stone')\n"
                    "print(vb.check())")
        self.assertNotIn("Stone", t)

    def _frame_scene(self):
        self.ex("h = vb.mesh('monkey','Hero'); vb.ground(h)\n"
                "vb.mesh('cylinder','Pole', radius=.1, depth=4, loc=(-1.6,1,2))\n"
                "vb.mesh('icosphere','Far', radius=.3, loc=(40,30,.3))\n"
                "vb.studio(h)")

    def test_frame_report_flags_cut_outside_background(self):
        self._frame_scene()
        t = self.c.call("view", mode="text")["text"]
        self.assertIn("Pole(top)", t)          # cut at the top edge
        self.assertIn("outside: Far", t)
        self.assertIn("background (cut/fills frame): Floor", t)
        self.assertRegex(t, r"subject x[\d.]+-[\d.]+ y[\d.]+-[\d.]+")

    def test_frame_camera_ignores_ground_plane(self):
        self._frame_scene()
        self.ex("vb.delete('Far'); vb.frame_camera(margin=1.2)")
        t = self.ex("print(vb.frame())")
        self.assertNotIn("subject cut off", t)
        fill_h = int(re.search(r"h(\d+)%\)", t).group(1))
        self.assertGreater(fill_h, 50, t)       # was ~14% when the floor plane was framed too

    def test_view_target_and_render_exposure(self):
        self._frame_scene()
        r = self.c.call("view", view="persp", target="Pole", size=128)
        self.assertTrue(r["ok"], r["text"])
        self.assertIn("target=Pole", r["text"])
        bad = self.c.call("view", view="persp", target="Poel", size=128)
        self.assertFalse(bad["ok"])
        self.assertIn("Pole", bad["text"])      # did-you-mean
        t = self.ex("vb.render(res=(64,36), engine='CYCLES', samples=2)")
        self.assertIn("exposure: mean", t)


    def test_error_reports_partial_changes_and_rerun_duplicates(self):
        r = self.c.call("exec", code="vb.mesh('cube','Dup')\nvb.materal('x')", diff=False)
        self.assertFalse(r["ok"])
        self.assertIn("partial changes before the error", r["text"])
        self.assertIn("+Dup MESH", r["text"])
        self.assertIn("vb has: mat", r["text"])           # did-you-mean for vb helpers
        r = self.c.call("exec", code="vb.mesh('cube','Dup')")
        self.assertIn("!overlaps 'Dup' exactly", r["text"])

    def test_shader_result_can_be_assigned(self):
        self.ex("o = vb.mesh('cube','S')\nvb.assign(o, vb.shader('Glow', 'principled; Roughness=.3'))")
        self.assertEqual(self.val("[s.material.name for s in D.objects['S'].material_slots]"), ["Glow"])
        self.assertEqual(self.ex("print(vb.help().count('shade('), vb.help().count('smooth('))").strip(), "1 1")


    def test_headless_undo_redo(self):
        self.ex("vb.mesh('cube','U1')")
        self.ex("vb.mat('Unused', color='#f00')\ng = D.node_groups.new('Kept', 'ShaderNodeTree'); g.use_fake_user = True")
        self.ex("print(len(D.objects))")                  # read-only: must not become an undo step
        self.ex("vb.mesh('cube','U2', loc=(3,0,0))")
        self.ex("vb.delete('U1')")
        r = self.c.call("undo", steps=1)
        self.assertTrue(r["ok"], r["text"])
        self.assertEqual(self.val("sorted(o.name for o in C.scene.objects if o.name.startswith('U'))"), ["U1", "U2"])
        # unused data and fake users survive the snapshot round trip
        self.assertEqual(self.val("('Unused' in D.materials, D.node_groups['Kept'].use_fake_user)"), (True, True))
        self.c.call("undo", steps=2)                      # back to: only U1, before 'Unused' was made
        self.assertEqual(self.val("(sorted(o.name for o in C.scene.objects), 'Unused' in D.materials)"), (["U1"], False))
        self.c.call("redo", steps=1)                      # 'Unused' + 'Kept' again, no U2 yet
        self.assertEqual(self.val("(sorted(o.name for o in C.scene.objects), 'Unused' in D.materials)"), (["U1"], True))
        self.c.call("redo", steps=1)
        self.assertEqual(self.val("sorted(o.name for o in C.scene.objects if o.name.startswith('U'))"), ["U1", "U2"])
        self.assertTrue(self.val("C.scene.objects['U2'].type == 'MESH'"))

    def test_reload_addon_picks_up_edits(self):
        code = (
            "import os\n"
            "d = bpy.utils.user_resource('SCRIPTS', path='addons', create=True)\n"
            "f = os.path.join(d, 'vb_reload_probe.py')\n"
            "src = 'bl_info = {\"name\": \"probe\", \"blender\": (4, 2, 0), \"category\": \"Object\"}\\n"
            "import bpy\\nV = %d\\ndef register():\\n    bpy.types.Scene.vb_probe = V\\n"
            "def unregister():\\n    del bpy.types.Scene.vb_probe\\n'\n"
            "open(f, 'w').write(src % 1); vb.reload_addon('vb_reload_probe'); a = bpy.types.Scene.vb_probe\n"
            "open(f, 'w').write(src % 2); vb.reload_addon('vb_reload_probe'); b = bpy.types.Scene.vb_probe\n"
            "import addon_utils; addon_utils.disable('vb_reload_probe'); os.remove(f)\n"
            "(a, b)")
        t = self.ex(code)
        self.assertTrue(t.strip().endswith("=> (1,2)"), t)
        self.assertNotIn("meta-data", t)


# material check inside node groups and procedural mistakes: helpers for the snippets below
MAT = PKG + """
vb.clear()
import importlib
D_ = importlib.import_module(P.__name__ + '.doctor')
def img(n, cs='sRGB', path=None):
    i = bpy.data.images.new(n, 4, 4); i.colorspace_settings.name = cs
    if path:
        i.source = 'FILE'; i.filepath = path
    return i
def grp(name, ins=(), outs=()):
    g = bpy.data.node_groups.new(name, 'ShaderNodeTree')
    for n, t in ins:
        g.interface.new_socket(n, in_out='INPUT', socket_type='NodeSocket' + t)
    for n, t in outs:
        g.interface.new_socket(n, in_out='OUTPUT', socket_type='NodeSocket' + t)
    return g, g.nodes.new('NodeGroupInput'), g.nodes.new('NodeGroupOutput')
def inst(nt, g):
    n = nt.nodes.new('ShaderNodeGroup'); n.node_tree = g
    return n
def issues(*names):
    return D_._material_issues([bpy.data.materials[n] for n in names], list(bpy.context.scene.objects))
"""
# group Bark: an sRGB normal map and an sRGB roughness map inside, a missing image on an output nobody uses
BARK = MAT + """
bark, gi, go = grp('Bark', [('Vec', 'Vector')], [('Normal', 'Vector'), ('Rough', 'Float'), ('Spare', 'Color')])
t = bark.nodes.new('ShaderNodeTexImage'); t.image = img('bark_nor.png')
nm = bark.nodes.new('ShaderNodeNormalMap')
bark.links.new(t.outputs['Color'], nm.inputs['Color']); bark.links.new(nm.outputs[0], go.inputs['Normal'])
r = bark.nodes.new('ShaderNodeTexImage'); r.image = img('bark_rough.png')
bark.links.new(r.outputs['Color'], go.inputs['Rough'])
u = bark.nodes.new('ShaderNodeTexImage'); u.image = img('gone.png', path='/nonexistent/gone.png')
bark.links.new(u.outputs['Color'], go.inputs['Spare'])
def wood(name):
    m = vb.mat(name); nt = m.node_tree; bs = nt.nodes['Principled BSDF']
    a, b = inst(nt, bark), inst(nt, bark)                    # the group used twice
    nt.links.new(a.outputs['Normal'], bs.inputs['Normal']); nt.links.new(b.outputs['Normal'], bs.inputs['Coat Normal'])
    nt.links.new(b.outputs['Rough'], bs.inputs['Roughness'])
    inst(nt, bark)                                           # a leftover instance: not rendered
    return m
wood('Wood'); wood('Wood2')
"""


class MaterialCheck(BlenderCase):
    """Material check: images inside (nested) node groups and procedural mistakes."""

    def test_group_colour_space_reuse_and_reach(self):
        r = self.val("issues('Wood', 'Wood2')", BARK)
        fix = "-> bpy.data.images['{}'].colorspace_settings.name = 'Non-Color'"
        self.assertEqual(r, [
            "materials Wood, Wood2: group Bark > image 'bark_nor.png' is sRGB but drives the normal map (data, "
            "values come out wrong) " + fix.format("bark_nor.png"),
            "materials Wood, Wood2: group Bark > image 'bark_rough.png' is sRGB but drives Roughness in the material "
            "(data, values come out wrong) " + fix.format("bark_rough.png")])   # once per group, unused 'Spare' silent
        r = self.val("issues('Wood')", BARK + (
            "for i in ('bark_nor.png', 'bark_rough.png'): bpy.data.images[i].colorspace_settings.name = 'Non-Color'\n"
            "tint, gi, go = grp('Tint', outs=[('Col', 'Color')])\n"   # a colour map left Non-Color
            "t = tint.nodes.new('ShaderNodeTexImage'); t.image = img('albedo.png', 'Non-Color')\n"
            "tint.links.new(t.outputs['Color'], go.inputs['Col'])\n"
            "nt = bpy.data.materials['Wood'].node_tree\n"
            "nt.links.new(inst(nt, tint).outputs[0], nt.nodes['Principled BSDF'].inputs['Base Color'])"))
        self.assertEqual(r, ["material Wood: group Tint > image 'albedo.png' is Non-Color but drives Base Color in the "
                             "material (washed-out colours) -> bpy.data.images['albedo.png'].colorspace_settings.name "
                             "= 'sRGB'"])
        r = self.val("issues('Wood')", BARK + (     # missing file inside a group on a used output
            "nt = bpy.data.materials['Wood'].node_tree\n"
            "nt.links.new(nt.nodes['Group'].outputs['Spare'], nt.nodes['Principled BSDF'].inputs['Base Color'])"))
        self.assertIn("material Wood: group Bark > image 'gone.png' not found at /nonexistent/gone.png (renders "
                      "magenta) -> fix image.filepath", r)

    def test_nested_groups_inputs_and_uv(self):
        pre = MAT + (
            "inner, gi, go = grp('Inner', [('S', 'Float'), ('Col', 'Color'), ('Vec', 'Vector')],"
            " [('Fac', 'Float'), ('N', 'Vector'), ('Img', 'Color')])\n"
            "nz = inner.nodes.new('ShaderNodeTexNoise'); inner.links.new(gi.outputs['S'], nz.inputs['Scale'])\n"
            "inner.links.new(nz.outputs['Fac'], go.inputs['Fac'])\n"
            "nm = inner.nodes.new('ShaderNodeNormalMap'); inner.links.new(gi.outputs['Col'], nm.inputs['Color'])\n"
            "inner.links.new(nm.outputs[0], go.inputs['N'])\n"
            "t = inner.nodes.new('ShaderNodeTexImage'); t.image = img('deep.png')\n"
            "inner.links.new(gi.outputs['Vec'], t.inputs['Vector'])\n"
            "inner.links.new(t.outputs['Color'], go.inputs['Img'])\n"
            "outer, gi, go = grp('Outer', [('S', 'Float'), ('Vec', 'Vector')], [('Fac', 'Float'), ('N', 'Vector'),"
            " ('Img', 'Color')])\n"
            "n = inst(outer, inner); outer.links.new(gi.outputs['S'], n.inputs['S'])\n"
            "outer.links.new(gi.outputs['Vec'], n.inputs['Vec'])\n"
            "oi = outer.nodes.new('ShaderNodeTexImage'); oi.image = img('outer_nrm.png')\n"
            "outer.links.new(oi.outputs['Color'], n.inputs['Col'])\n"
            "tc = outer.nodes.new('ShaderNodeTexCoord')\n"
            "outer.links.new(tc.outputs['Generated'], oi.inputs['Vector'])\n"
            "for k in ('Fac', 'N', 'Img'): outer.links.new(n.outputs[k], go.inputs[k])\n"
            "m = vb.mat('Rock'); nt = m.node_tree; bs = nt.nodes['Principled BSDF']; g = inst(nt, outer)\n"
            "g.inputs['S'].default_value = 0\n"
            "nt.links.new(g.outputs['Fac'], bs.inputs['Roughness'])\n"
            "nt.links.new(g.outputs['N'], bs.inputs['Normal'])\n"
            "nt.links.new(g.outputs['Img'], bs.inputs['Base Color'])\n"
            "me = bpy.data.meshes.new('Slab'); me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0)], [], [(0, 1, 2)])\n"
            "o = bpy.data.objects.new('Slab', me); bpy.context.scene.collection.objects.link(o); vb.assign(o, m)\n")
        r = self.val("issues('Rock')", pre)
        self.assertIn("material Rock: group Outer > image 'outer_nrm.png' is sRGB but drives the normal map in group "
                      "Outer > Inner (data, values come out wrong)", r[0])
        self.assertEqual(r[1:], ["material Rock: input 'S' of group node 'Group' is 0 and drives the Scale of node "
                                 "'Noise Texture' in group Outer > Inner (renders one flat value) -> set it "
                                 "(default 5)"])
        # UVs: the vector reaches 'deep.png' through both groups; Generated coordinates need none
        uv = ("tc = nt.nodes.new('ShaderNodeTexCoord'); mp = nt.nodes.new('ShaderNodeMapping')\n"
              "nt.links.new(tc.outputs['{}'], mp.inputs['Vector']); nt.links.new(mp.outputs[0], g.inputs['Vec'])\n"
              "v = nt.nodes.new('ShaderNodeValue'); v.outputs[0].default_value = 4\n"   # a linked Scale is fine
              "nt.links.new(v.outputs[0], g.inputs['S'])\n"
              "bpy.data.images['outer_nrm.png'].colorspace_settings.name = 'Non-Color'\n")
        r = self.val("issues('Rock')", pre + uv.format("UV"))
        self.assertEqual(r, ["Slab has no UV map but material Rock maps image 'deep.png' by UV (renders one flat "
                             "colour) -> vb.uv(['Slab'])"])
        self.assertEqual(self.val("issues('Rock')", pre + uv.format("Generated")), [])

    def test_procedural_mistakes(self):
        pre = MAT + (
            "m = vb.mat('Proc'); nt = m.node_tree; bs = nt.nodes['Principled BSDF']\n"
            "def tex(t, sock, scale=0):\n"
            "    n = nt.nodes.new(t); n.inputs['Scale'].default_value = scale\n"
            "    nt.links.new(n.outputs[0], bs.inputs[sock]); return n\n"
            "tex('ShaderNodeTexNoise', 'Roughness'); tex('ShaderNodeTexBrick', 'Metallic', 5)\n"
            "w = tex('ShaderNodeTexWave', 'Coat Weight'); v = nt.nodes.new('ShaderNodeValue')\n"
            "v.outputs[0].default_value = 3; nt.links.new(v.outputs[0], w.inputs['Scale'])\n"   # linked: fine
            "nt.nodes.new('ShaderNodeTexMagic').inputs['Scale'].default_value = 0\n"           # unconnected: fine
            "mp = nt.nodes.new('ShaderNodeMapping'); vo = tex('ShaderNodeTexVoronoi', 'Sheen Weight', 5)\n"
            "nt.links.new(mp.outputs[0], vo.inputs['Vector'])\n"
            "d = nt.nodes.new('ShaderNodeMath'); d.operation = 'DIVIDE'; d.inputs[1].default_value = 0\n"
            "nt.links.new(d.outputs[0], bs.inputs['Specular IOR Level'])\n"
            "x = nt.nodes.new('ShaderNodeMath'); x.operation = 'MULTIPLY'; x.inputs[1].default_value = 0\n"
            "nt.links.new(x.outputs[0], bs.inputs['Subsurface Weight'])\n"                    # times 0: fine
            "bs.inputs['Alpha'].default_value = 0\n"
            "z, zi, zo = grp('Zero', outs=[('Fac', 'Float')]); zn = z.nodes.new('ShaderNodeTexNoise')\n"
            "zn.inputs['Scale'].default_value = 0; z.links.new(zn.outputs[0], zo.inputs[0]); inst(nt, z)\n")  # unlinked
        r = self.val("issues('Proc')", pre)
        self.assertEqual(sorted(r), sorted([
            "material Proc: node 'Noise Texture' has Scale 0 (renders one flat value) -> set Scale (default 5)",
            "material Proc: node 'Mapping' has nothing linked to Vector (textures after it render one flat value) "
            "-> link a Texture Coordinate output (UV/Generated/Object) to it",
            "material Proc: node 'Math' divides by 0 (outputs 0) -> set its second value",
            "material Proc: node 'Principled BSDF' has Alpha 0 (renders invisible) -> Alpha 1 (for glass: "
            "Transmission Weight 1)"]))
        fixed = (
            "nt.nodes['Noise Texture'].inputs['Scale'].default_value = 5; d.inputs[1].default_value = 2\n"
            "tc = nt.nodes.new('ShaderNodeTexCoord'); nt.links.new(tc.outputs['Object'], mp.inputs['Vector'])\n"
            "bs.inputs['Alpha'].keyframe_insert('default_value', frame=1)\n")   # animated (a fade-in): fine
        self.assertEqual(self.val("issues('Proc')", pre + fixed), [])
        r = self.val("issues('Proc')", pre + fixed + "mp.inputs['Scale'].default_value = (0, 0, 0)")
        self.assertEqual(r, ["material Proc: node 'Mapping' has Scale (0, 0, 0) (textures after it render one flat "
                             "value) -> Scale (1, 1, 1)"])
        self.assertEqual(self.val("issues('Proc')", pre + fixed + "mp.inputs['Scale'].default_value = (1, 1, 0)"), [])
        # Alpha 0 behind a Mix Shader (a cut-out) is a choice; a Value node of 0 on Scale is not
        r = self.val("issues('Proc')", pre + fixed + (
            "bs.inputs['Alpha'].keyframe_delete('default_value', frame=1)\n"
            "mx = nt.nodes.new('ShaderNodeMixShader'); out = nt.nodes['Material Output']\n"
            "nt.links.new(bs.outputs[0], mx.inputs[1]); nt.links.new(mx.outputs[0], out.inputs['Surface'])\n"
            "v.outputs[0].default_value = 0"))
        self.assertEqual(r, ["material Proc: node 'Value' is 0 and drives the Scale of node 'Wave Texture' "
                             "(renders one flat value) -> set it (default 5)"])
        # the world tree is checked the same way (whole-scene check)
        t = self.ex("vb.clear(); vb.mesh('cube', 'Box'); w = bpy.context.scene.world; nt = w.node_tree\n"
                    "n = nt.nodes.new('ShaderNodeTexNoise'); n.inputs['Scale'].default_value = 0\n"
                    "nt.links.new(n.outputs['Color'], nt.nodes['Background'].inputs['Color'])\nprint(vb.check())\n"
                    "nt.nodes.remove(n)", diff=False)
        self.assertIn(f"world {self.val('bpy.context.scene.world.name')}: node 'Noise Texture' has Scale 0", t)

    def test_auto_check_after_group_edit(self):
        self.ex(MAT + (
            "g, gi, go = grp('Rough', outs=[('Fac', 'Float')])\n"
            "n = g.nodes.new('ShaderNodeTexNoise'); g.links.new(n.outputs['Fac'], go.inputs['Fac'])\n"
            "m = vb.mat('Stone'); nt = m.node_tree\n"
            "nt.links.new(inst(nt, g).outputs[0], nt.nodes['Principled BSDF'].inputs['Roughness'])\n"
            "vb.assign(vb.mesh('cube', 'Block'), m)"), diff=False)
        t = self.ex("bpy.data.node_groups['Rough'].nodes['Noise Texture'].inputs['Scale'].default_value = 0")
        self.assertIn("check: material Stone: group Rough > node 'Noise Texture' has Scale 0", t)
        t = self.ex("bpy.data.node_groups['Rough'].nodes['Noise Texture'].inputs['Scale'].default_value = 5")
        self.assertNotIn("check:", t)


class PolyHaven(unittest.TestCase):
    """Needs network access to api.polyhaven.com / dl.polyhaven.org (skipped when offline)."""

    @classmethod
    def setUpClass(cls):
        import urllib.request
        try:
            urllib.request.urlopen(urllib.request.Request("https://api.polyhaven.com/types",
                                                          headers={"User-Agent": "VibeBlend-tests"}), timeout=8).read()
        except Exception as e:  # noqa: BLE001
            raise unittest.SkipTest(f"Poly Haven offline: {e}")
        cls.port = free_port()
        cls.proc = start_headless(port=cls.port, wait=180)
        cls.c = Client(port=cls.port)
        cls.c.connect(timeout=10)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.c.call("quit")
        except Exception:
            pass
        cls.c.close()
        try:
            cls.proc.wait(timeout=20)
        except Exception:
            cls.proc.kill()

    def ex(self, code):
        r = self.c.call("exec", code=code, diff=False)
        self.assertTrue(r["ok"], r["text"])
        return r["text"]

    def test_search_hdri_texture_model(self):
        t = self.ex("print(vb.ph_search('studio', 'hdri', 3)); print(vb.ph_search('wood floor', 'texture', 2))")
        self.assertRegex(t, r"(?m)^\w*studio\w*  ")
        self.assertRegex(t, r"\d(\.\d+)?x\d(\.\d+)?m")              # real-world tile size
        t = self.ex("vb.clear(); o = vb.mesh('cube','T')\nprint(vb.ph_hdri('studio small 09', res='1k'))\n"
                    "m = vb.ph_texture('wood floor', objs=o)\n"
                    "print(sorted(n.image.colorspace_settings.name for n in m.node_tree.nodes if n.bl_idname=='ShaderNodeTexImage'))")
        self.assertIn("studio_small_09", t)
        self.assertIn("box-projected", t)
        self.assertIn("'Non-Color', 'Non-Color', 'sRGB'", t)
        t = self.ex("objs = vb.ph_model('modern arm chair 01')\nprint(len(objs), objs[0].users_collection[0].name)")
        self.assertNotIn("| INFO:", t)                                 # importer chatter filtered
        self.assertIn("modern_arm_chair_01", t)


class ConfigSnippets(unittest.TestCase):
    def run_cli(self, *args):
        env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
        return subprocess.run([sys.executable, "-m", "vibeblend", *args], capture_output=True, text=True, env=env).stdout

    def test_source_checkout_adds_pythonpath(self):
        self.assertIn("PYTHONPATH=", self.run_cli("config", "claude"))
        self.assertIn('"PYTHONPATH"', self.run_cli("config", "desktop"))

    def test_setup_print(self):
        out = self.run_cli("setup", "--print")
        self.assertIn("claude mcp add --scope user", out)
        self.assertIn("-m vibeblend mcp", out)
        self.assertIn(sys.executable, out)

    def test_plugin_starts_via_wrapper(self):
        import json
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            srv = json.load(f)["mcpServers"]["blender"]
        # python3 is a Microsoft Store stub on many Windows machines; the wrapper picks a working interpreter
        self.assertEqual(srv["command"], "${CLAUDE_PLUGIN_ROOT}/skills/blender/scripts/vb")
        self.assertEqual(srv["args"], ["mcp"])

    def test_http_snippet(self):
        self.assertIn("--transport http blender http://127.0.0.1:", self.run_cli("config", "claude", "--http"))
        self.assertIn('"type": "http"', self.run_cli("config", "vscode", "--http"))



class Recovery(unittest.TestCase):
    """The MCP bridge restarts a crashed / hung headless Blender and restores the scene."""

    def test_crash_and_hang_recovery(self):
        from vibeblend.mcp_server import Bridge
        keys = ("VIBEBLEND_PORT", "VIBEBLEND_TIMEOUT")
        old = {k: os.environ.get(k) for k in keys}
        os.environ["VIBEBLEND_PORT"], os.environ["VIBEBLEND_TIMEOUT"] = str(free_port()), "8"
        b = Bridge()
        try:
            b.call("exec", code="vb.clear(); vb.mesh('cube','Keep')")
            # faulthandler._sigsegv() raises SIGSEGV on every OS (Windows turns ctypes access violations into OSError)
            r = b.call("exec", code="import faulthandler\nvb.mesh('cube','Lost')\nfaulthandler._sigsegv()")
            self.assertFalse(r["ok"])
            self.assertIn("crashed during 'exec'", r["text"])
            self.assertIn("scene restored to the state before the call that failed", r["text"])
            names = "sorted(o.name for o in bpy.data.objects)"
            self.assertIn("['Keep']", b.call("exec", code=names, diff=False)["text"])
            r = b.call("exec", code="vb.mesh('cube','Lost2')\nwhile True: pass")
            self.assertIn("did not answer within 8s", r["text"])
            self.assertIn("scene restored", r["text"])
            self.assertIn("['Keep']", b.call("exec", code=names, diff=False)["text"])
            self.assertIn("nothing to undo", b.call("undo")["text"])   # history was reset, the tool still works
            self.assertNotIn("_undo_", b.call("checkpoint", action="list")["text"])
            b.call("checkpoint", action="save", name="rec_test")     # a named restore is what a crash brings back
            b.call("exec", code="vb.mesh('cube','Extra')")
            b.call("checkpoint", action="restore", name="rec_test")
            b.proc.kill()                                           # dies between calls
            b.proc.wait()
            r = b.call("exec", code=names, diff=False)
            self.assertIn("stopped answering", r["text"])
            self.assertIn("scene restored to checkpoint 'rec_test'", r["text"])
            self.assertIn("['Keep']", r["text"])                    # 'Extra' came after the checkpoint
            b.call("checkpoint", action="delete", name="rec_test")
            b.call("exec", code="1")                                # read-only call: snapshot = exact state
            b.proc.kill()
            b.proc.wait()
            r = b.call("exec", code=names, diff=False)
            self.assertIn("scene restored to the last state (nothing lost)", r["text"])
            self.assertIn("['Keep']", r["text"])
        finally:
            try:
                b.client.call("quit")
            except Exception:
                pass
            if b.proc is not None:
                try:
                    b.proc.wait(timeout=10)
                except Exception:
                    b.proc.kill()
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_busy_foreign_blender_is_never_replaced(self):
        from vibeblend.mcp_server import Bridge
        port = free_port()
        proc = start_headless(port=port, wait=180)       # not started by the bridge (like a GUI Blender)
        keys = ("VIBEBLEND_PORT", "VIBEBLEND_TIMEOUT", "VIBEBLEND_AUTOLAUNCH")
        old = {k: os.environ.get(k) for k in keys}
        os.environ.update(VIBEBLEND_PORT=str(port), VIBEBLEND_TIMEOUT="3", VIBEBLEND_AUTOLAUNCH="1")
        b = Bridge()
        try:
            b.call("exec", code="vb.mesh('cube','Mine')")
            r = b.call("exec", code="import time\ntime.sleep(7)")
            self.assertIn("did not answer within 3s", r["text"])
            self.assertIn("still busy", b.call("exec", code="1")["text"])
            self.assertIsNone(b.proc)                    # no replacement Blender was started
            import time
            time.sleep(3)
            self.assertIn("Mine", b.call("exec", code="[o.name for o in bpy.data.objects]", diff=False)["text"])
        finally:
            try:
                Client(port=port).call("quit")
            except Exception:
                pass
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

if __name__ == "__main__":
    unittest.main()
