"""End-to-end tests against a real headless Blender (pip `bpy` or a Blender binary).

  VIBEBLEND_PYTHON=/path/to/python-with-bpy python -m unittest tests.test_e2e -v
  VIBEBLEND_BLENDER=/path/to/blender        python -m unittest tests.test_e2e -v

Each test class run starts one headless server on a free port.
"""
import base64
import math
import os
import re
import socket
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class E2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = start_headless(port=cls.port, wait=180)
        cls.c = Client(port=cls.port)
        cls.c.connect(timeout=10)
        info = cls.c.call("ping")["text"]
        cls.version = tuple(int(x) for x in re.search(r"Blender (\d+)\.(\d+)", info).groups())
        print(f"\n== {info}", file=sys.stderr)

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

    # helpers
    def ex(self, code, ok=True, **kw):
        r = self.c.call("exec", code=code, **kw)
        if ok is not None:
            self.assertEqual(r["ok"], ok, r["text"])
        return r["text"]

    def val(self, expr):
        """Evaluate an expression in Blender and return the python value (via repr round trip)."""
        t = self.ex(f"repr({expr})", diff=False)
        import ast
        return ast.literal_eval(ast.literal_eval(t[3:].strip()))

    def setUp(self):
        self.ex("vb.clear()\nimport bpy\nbpy.context.scene.frame_set(1)", diff=False)

    # ---------------------------------------------------------- exec basics
    def test_exec_last_expression_and_stdout(self):
        t = self.ex("print('hello')\n1+2")
        self.assertIn("hello", t)
        self.assertIn("=> 3", t)

    def test_namespace_persists(self):
        self.ex("myvar = 41", diff=False)
        self.assertIn("=> 42", self.ex("myvar + 1"))

    def test_diff_reports_changes(self):
        t = self.ex("vb.mesh('cube','A',loc=(1,2,3))")
        self.assertIn("+A MESH @(1,2,3)", t)
        t = self.ex("D.objects['A'].location.x = 5")
        self.assertIn("~A loc(1,2,3)->(5,2,3)", t)
        t = self.ex("vb.delete('A')")
        self.assertIn("-A", t)

    def test_no_diff_when_disabled(self):
        t = self.ex("vb.mesh('cube','Q')", diff=False)
        self.assertNotIn("+Q", t)

    def test_error_attr_hint(self):
        t = self.ex("vb.mesh('cube','A')\nD.objects['A'].locaton = (0,0,0)", ok=False)
        self.assertIn("AttributeError", t)
        self.assertIn("location", t.split("hint:")[1])
        self.assertIn("@L2", t)

    def test_error_key_hint(self):
        t = self.ex("m = vb.mat('M')\nb = m.node_tree.nodes['Principled BSDF']\nb.inputs['Emision Strength'].default_value = 1", ok=False)
        self.assertIn("'Emission Strength'", t)

    def test_error_operator_kw_hint(self):
        t = self.ex("bpy.ops.mesh.primitive_cube_add(sizee=2)", ok=False)
        self.assertIn("params: size", t)

    def test_error_enum_hint(self):
        t = self.ex("C.scene.render.engine = 'CYCLESS'", ok=False)
        self.assertIn("CYCLES", t.split("hint:")[-1])

    def test_syntax_error(self):
        t = self.ex("x = (1,", ok=False)
        self.assertIn("SyntaxError", t)

    def test_lint_engine_autofix(self):
        if self.version >= (5, 0):
            t = self.ex("C.scene.render.engine = 'BLENDER_EEVEE_NEXT'\nC.scene.render.engine")
            self.assertIn("'BLENDER_EEVEE'", t)
        else:
            t = self.ex("C.scene.render.engine = 'BLENDER_EEVEE'\nC.scene.render.engine")
            self.assertIn("'BLENDER_EEVEE_NEXT'", t)
        self.assertIn("autofix", t)

    def test_lint_principled_autofix(self):
        t = self.ex("m = vb.mat('L')\nbsdf = m.node_tree.nodes['Principled BSDF']\nbsdf.inputs['Specular'].default_value = 0.3\nround(bsdf.inputs['Specular IOR Level'].default_value, 3)")
        self.assertIn("=> 0.3", t)

    def test_lint_fcurves_hint(self):
        if self.version < (5, 0):
            self.skipTest("5.0+")
        t = self.ex("o = vb.mesh('cube','K')\no.keyframe_insert('location', frame=1)\no.animation_data.action.fcurves", ok=False)
        self.assertIn("vb.fcurves", t)

    # ---------------------------------------------------------- scene / inspect / api
    def test_scene_summary(self):
        self.ex("vb.mesh('sphere','Ball',loc=(0,0,1),mat=vb.mat('Red',color='#ff0000'))\nvb.light('POINT',loc=(0,0,5))")
        t = self.c.call("scene")["text"]
        self.assertIn("Ball MESH @(0,0,1)", t)
        self.assertIn("m[Red]", t)
        self.assertIn("LIGHT:POINT", t)
        t = self.c.call("scene", filter="LIGHT")["text"]
        self.assertNotIn("Ball", t)

    def test_inspect_object_and_material(self):
        self.ex("o=vb.mesh('cube','I',mat=vb.mat('IM',color='#00ff00',rough=.2))\nvb.mod(o,'BEVEL',width=.05,segments=3)")
        t = self.c.call("inspect", target="I")["text"]
        self.assertIn("mod 'Bevel' BEVEL", t)
        self.assertIn("width=0.05", t)
        t = self.c.call("inspect", target="IM")["text"]
        self.assertIn("Base Color=#00ff00", t)
        self.assertIn("Roughness=0.2", t)
        t = self.c.call("inspect", target="render")["text"]
        self.assertIn("render:", t)
        t = self.c.call("inspect", target="D.objects['I'].modifiers[0]")["text"]
        self.assertIn("segments=3", t)

    def test_api(self):
        t = self.c.call("api", query="Object.location")["text"]
        self.assertIn("float[3]", t)
        t = self.c.call("api", query="Principled")["text"]
        self.assertIn("Base Color", t)
        t = self.c.call("api", query="bpy.ops.mesh.primitive_cube_add")["text"]
        self.assertIn("size", t)
        t = self.c.call("api", query="?bevel")["text"]
        self.assertIn("BevelModifier", t)
        t = self.c.call("api", query="modifier BEVEL")["text"]
        self.assertIn("segments", t)
        t = self.c.call("api", query="RenderSettings.engine")["text"]
        self.assertIn("CYCLES", t)
        t = self.c.call("api", query="Objekt")["text"]
        self.assertIn("Object", t)

    # ---------------------------------------------------------- vb helpers
    def test_mesh_kinds(self):
        for k in ("cube", "plane", "grid", "circle", "sphere", "ico", "cylinder", "cone", "torus", "monkey"):
            t = self.ex(f"o = vb.mesh('{k}', 'm_{k}')\nlen(o.data.vertices) > 0")
            self.assertIn("=> True", t, k)
        self.assertEqual(self.val("tuple(round(x,3) for x in D.objects['m_cube'].dimensions)"), (2.0, 2.0, 2.0))
        self.assertEqual(self.val("tuple(round(x,3) for x in D.objects['m_plane'].dimensions)")[:2], (2.0, 2.0))
        self.assertEqual(self.val("tuple(round(x,3) for x in D.objects['m_cylinder'].dimensions)"), (2.0, 2.0, 2.0))

    def test_mesh_params(self):
        self.ex("o = vb.mesh('cube','D', dims=(4,1,0.5), loc=(1,1,1), rot=(0,0,90), smooth=30)")
        d = self.val("(tuple(round(x,3) for x in D.objects['D'].dimensions), tuple(D.objects['D'].scale))")
        self.assertEqual(d, ((4.0, 1.0, 0.5), (1.0, 1.0, 1.0)))  # in the mesh: modifiers work in metres
        self.ex("o = vb.mesh('cylinder','E', dims=(None, 0.5, 1.0), scale=2)")
        d = self.val("(tuple(round(x,3) for x in D.objects['E'].dimensions), tuple(D.objects['E'].scale))")
        self.assertEqual(d, ((4.0, 0.5, 1.0), (2.0, 2.0, 2.0)))
        self.assertAlmostEqual(self.val("D.objects['D'].rotation_euler.z"), math.pi / 2, places=4)

    def test_material(self):
        self.ex("m = vb.mat('G', color='#ffc030', metal=1, rough=.25, emit='#ff0000')")
        self.assertEqual(self.val("round(D.materials['G'].node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value,3)"), 1.0)
        self.assertEqual(self.val("D.materials['G'].node_tree.nodes['Principled BSDF'].inputs['Emission Strength'].default_value"), 5.0)
        self.ex("vb.mat('G', rough=.9)")  # update keeps other values
        self.assertEqual(self.val("round(D.materials['G'].node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value,3)"), 1.0)
        self.ex("vb.mat('T', alpha=.5)")

    def test_camera_look_at(self):
        self.ex("c = vb.camera(loc=(0,-10,0), target=(0,0,0))")
        fwd = self.val("tuple(round(x,3) for x in (D.objects['Camera'].matrix_world.to_3x3() @ Vector((0,0,-1))))")
        self.assertEqual(fwd, (0.0, 1.0, 0.0))
        self.ex("l = vb.light('SPOT', loc=(0,0,10), target=(0,0,0), spot=30)")
        bpy_ok = self.val("tuple(round(x,3) for x in (D.objects['Spot'].matrix_world.to_3x3() @ Vector((0,0,-1))))")
        self.assertEqual(bpy_ok, (0.0, 0.0, -1.0))

    def test_studio_and_render(self):
        self.ex("vb.mesh('monkey','S', mat=vb.mat('Gold', color='#ffc030', metal=1))\nvb.ground('S')\nvb.studio('S')")
        out = os.path.join(tempfile.gettempdir(), f"vb_test_{self.port}.png")
        t = self.ex(f"vb.render({out!r}, engine='WORKBENCH', res=(160,90))")
        self.assertTrue(os.path.exists(out), t)

    def test_modifiers_apply(self):
        self.ex("o = vb.mesh('cube','M')\nvb.mod(o,'SUBSURF',levels=1)\nvb.mod(o,'BEVEL',width=.1,angle_limit=30)")
        self.assertAlmostEqual(self.val("D.objects['M'].modifiers['Bevel'].angle_limit"), math.radians(30), places=4)
        self.ex("vb.apply('M','modifiers')")
        self.assertEqual(self.val("len(D.objects['M'].modifiers)"), 0)
        self.assertGreater(self.val("len(D.objects['M'].data.vertices)"), 8)
        t = self.ex("vb.mod('M','BEVLE')", ok=False)
        self.assertIn("ERR", t)

    def test_apply_transforms_and_layout(self):
        self.ex("o = vb.mesh('cube','T', loc=(0,0,5), scale=2)\nvb.apply('T','transforms')")
        self.assertEqual(self.val("tuple(D.objects['T'].scale)"), (1.0, 1.0, 1.0))
        self.assertEqual(self.val("tuple(round(x,3) for x in D.objects['T'].dimensions)"), (4.0, 4.0, 4.0))
        self.ex("vb.ground('T')")
        self.assertAlmostEqual(self.val("round(vb.bbox('T')[0].z, 4)"), 0.0)
        self.ex("b = vb.mesh('cube','Top', size=1)\nvb.place_on('Top','T')")
        self.assertAlmostEqual(self.val("round(vb.bbox('Top')[0].z, 4)"), 4.0)

    def test_dup_scatter_delete_collections(self):
        self.ex("o = vb.mesh('ico','Rock', radius=.3)\nvb.mesh('plane','Ground', size=10)")
        self.ex("cs = vb.scatter('Rock', 'Ground', count=20, seed=1)")
        self.assertEqual(self.val("len(D.collections['Rock_scatter'].objects)"), 20)
        self.ex("d = vb.dup('Rock', name='Rock2', loc=(5,0,0))")
        self.assertEqual(self.val("D.objects['Rock2'].location.x"), 5.0)
        self.ex("vb.collection('Props')\nvb.move('Rock2','Props')")
        self.assertEqual(self.val("D.objects['Rock2'].users_collection[0].name"), "Props")
        self.ex("vb.delete('Rock_scatter*')")
        self.assertEqual(self.val("len([o for o in D.objects if o.name.startswith('Rock_')])"), 0)

    def test_parent_join(self):
        self.ex("a=vb.mesh('cube','PA',loc=(2,0,0))\nb=vb.mesh('cube','PB',loc=(4,0,0))\nvb.parent('PB','PA')")
        self.assertEqual(self.val("D.objects['PB'].parent.name"), "PA")
        self.assertEqual(self.val("round(D.objects['PB'].matrix_world.translation.x,3)"), 4.0)
        self.ex("c=vb.mesh('cube','PC',loc=(0,5,0))\nvb.join(['PA','PC'])")
        self.assertNotIn("PC", self.val("[o.name for o in D.objects]"))
        self.assertEqual(self.val("len(D.objects['PA'].data.vertices)"), 16)

    def test_text_curve(self):
        self.ex("vb.text('Hello', size=2, extrude=.1)\nvb.curve([(0,0,0),(1,1,0),(2,0,1)], name='Path', kind='BEZIER', bevel=.05)")
        self.assertEqual(self.val("D.objects['Text'].data.body"), "Hello")
        self.assertEqual(self.val("len(D.objects['Path'].data.splines[0].bezier_points)"), 3)

    def test_animation(self):
        t = self.ex("o = vb.mesh('cube','An')\nvb.animate(o,'location',{1:(0,0,0),25:(0,0,4)}, interp='LINEAR')\nvb.animate(o,'rotation_euler',{1:(0,0,0),25:(0,0,90)})\nlen(vb.fcurves(o))")
        self.assertIn("=> 6", t)
        self.ex("C.scene.frame_set(13)", diff=False)
        self.assertAlmostEqual(self.val("round(D.objects['An'].location.z,3)"), 2.0)
        self.ex("l = vb.light('POINT', name='Lamp')\nvb.animate(l, 'data.energy', {1: 10, 10: 100})")
        self.assertEqual(self.val("len(vb.fcurves(D.lights['Lamp']))"), 1)
        if self.version >= (4, 4):
            self.assertGreater(self.val("len(vb.channelbag('An').fcurves)"), 0)

    def test_shader_dsl_roundtrip(self):
        self.ex("""vb.shader('Wood', '''
noise = TexNoise; Scale=8; Detail=4
ramp = ColorRamp; ramp=[(0.2,'#3b2412'),(0.8,'#a0703c')]
noise.Fac > ramp.Fac
ramp.Color > Principled BSDF.Base Color
noise > Principled BSDF.Roughness
''')""")
        d1 = self.c.call("inspect", target="mat:Wood")["text"]
        self.assertIn("ramp=[(0.2,'#3b2412'),(0.8,'#a0703c')]", d1)
        body = "\n".join(l for l in d1.splitlines() if not l.startswith("#"))
        self.ex(f"vb.shader('Wood2', {body!r}, clear=True)")
        d2 = self.c.call("inspect", target="mat:Wood2")["text"]
        strip = lambda d: [l for l in d.splitlines() if not l.startswith("#")]  # noqa: E731
        self.assertEqual(sorted(strip(d1)), sorted(strip(d2)))
        # idempotent: applying twice does not duplicate
        self.ex(f"vb.shader('Wood2', {body!r})")
        self.assertEqual(self.val("len(D.materials['Wood2'].node_tree.links)"), self.val("len(D.materials['Wood'].node_tree.links)"))

    def test_dsl_errors(self):
        t = self.ex("vb.shader('E', 'n = TexNoize')", ok=False)
        self.assertIn("TexNoise", t)
        t = self.ex("vb.shader('E', 'n = TexNoise; Scael=3')", ok=False)
        self.assertIn("Scale", t)
        t = self.ex("vb.shader('E', 'n = TexNoise\\nn.Fac > Principled BSDF.Rough')", ok=False)
        self.assertIn("Roughness", t)

    def test_geometry_nodes(self):
        self.ex("""o = vb.mesh('plane','GNO')
vb.gn(o, '''
in Count: Int = 5 [1..50]
in Size: Float = 0.2
grid = MeshGrid; Size X=4; Size Y=4
pts = MeshToPoints
inst = InstanceOnPoints
ico = MeshIcoSphere
in.Count > grid.Vertices X
in.Count > grid.Vertices Y
in.Size > ico.Radius
grid > pts
pts > inst.Points
ico.Mesh > inst.Instance
real = RealizeInstances
inst > real
real > out.Geometry
''', clear=True)""")
        self.assertEqual(self.val("len(D.objects['GNO'].evaluated_get(C.evaluated_depsgraph_get()).data.vertices) > 0"), True)
        self.ex("vb.gn_set('GNO', Count=3)")
        t = self.c.call("inspect", target="GNO")["text"]
        self.assertIn("Count[", t)
        self.assertIn("=3", t)
        self.assertIn("Size[", t)
        self.assertIn("=0.2", t)

    def test_world(self):
        self.ex("vb.world('#202030', strength=0.5)")
        self.ex("vb.world(sky=True)")
        t = self.c.call("inspect", target="world")["text"]
        self.assertIn("TexSky", t)

    def test_help(self):
        t = self.ex("vb.help()")
        self.assertIn("mesh(", t)
        self.assertIn("node", self.ex("vb.help('dsl')").lower())

    # ---------------------------------------------------------- view / checkpoint
    def test_view(self):
        self.ex("vb.mesh('monkey','V')")
        for v in ("persp", "front", "quad"):
            r = self.c.call("view", view=v, size=256)
            self.assertTrue(r["ok"], r["text"])
            self.assertTrue(base64.b64decode(r["image"])[:2] == b"\xff\xd8")

    def test_checkpoint(self):
        self.ex("vb.mesh('cube','Keep', mat=vb.mat('KM'))")
        self.assertIn("saved", self.c.call("checkpoint", action="save", name="t1")["text"])
        self.ex("vb.delete('Keep')\nvb.mesh('sphere','Other')")
        self.assertIn("restored", self.c.call("checkpoint", action="restore", name="t1")["text"])
        names = self.val("sorted(o.name for o in C.scene.objects)")
        self.assertEqual(names, ["Keep"])
        self.assertEqual(self.val("D.objects['Keep'].material_slots[0].material.name"), "KM")
        self.assertIn("t1", self.c.call("checkpoint", action="list")["text"])

    # ---------------------------------------------------------- MCP over HTTP (same port)
    def test_mcp_http(self):
        import json
        import urllib.request
        url = f"http://127.0.0.1:{self.port}/mcp"

        def rpc(method, params=None, mid=1):
            body = json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}).encode()
            req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.headers, json.loads(r.read() or b"null")

        st, h, r = rpc("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(st, 200)
        self.assertTrue(h.get("Mcp-Session-Id"))
        self.assertEqual(r["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(len(rpc("tools/list")[2]["result"]["tools"]), 6)
        r = rpc("tools/call", {"name": "python", "arguments": {"code": "vb.mesh('cube','H')"}})[2]["result"]
        self.assertFalse(r["isError"])
        self.assertIn("+H MESH", r["content"][0]["text"])
        r = rpc("resources/read", {"uri": "blender://object/H"})[2]
        self.assertIn("H", r["result"]["contents"][0]["text"])
        code = "D.materials.new('BareM'); D.collections.new('EmptyC'); vb.mesh('cube','scene')"
        self.assertFalse(rpc("tools/call", {"name": "python", "arguments": {"code": code}})[2]["result"]["isError"])
        for uri in ("blender://material/BareM", "blender://collection/EmptyC", "blender://object/scene"):
            r = rpc("resources/read", {"uri": uri})[2]
            self.assertIn("contents", r["result"], uri)
        self.assertIn("MESH", rpc("resources/read", {"uri": "blender://object/scene"})[2]["result"]["contents"][0]["text"])
        for kind in ("object", "material", "collection"):
            r = rpc("resources/read", {"uri": "blender://%s/NoSuchThing" % kind})[2]
            self.assertEqual(r["error"]["code"], -32002)
        r = rpc("tools/call", {"name": "python", "arguments": {"code": "D.objects['H'].locaton"}})[2]["result"]
        self.assertTrue(r["isError"])
        self.assertIn("location", r["content"][0]["text"])
        r = rpc("tools/call", {"name": "view", "arguments": {"view": "front", "size": 128}})[2]["result"]
        self.assertEqual(r["content"][0]["type"], "image")
        note = urllib.request.Request(url, b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
                                      {"Content-Type": "application/json"})
        with urllib.request.urlopen(note) as resp:
            self.assertEqual(resp.status, 202)
        bad = urllib.request.Request(url, b"{}", {"Content-Type": "application/json", "Origin": "https://evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(bad)
        self.assertEqual(cm.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
